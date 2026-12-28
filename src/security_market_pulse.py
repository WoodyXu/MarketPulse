import argparse
import logging
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
project_root_text = str(PROJECT_ROOT)
if project_root_text in sys.path:
    sys.path.remove(project_root_text)
sys.path.insert(0, project_root_text)

from config.consts import START_DATE  # noqa: E402
from src.capital_market.equity_premium import import_equity_pe, load_equity_premium, update_equity_premium
from src.capital_market.indicators import (
    load_index_charts,
    load_margin_chart_data,
    load_shanghai_chinext_close_spread_data,
    load_top_concentration_data,
    load_turnover_chart_data,
)
from src.capital_market.macro.repository import load_monthly
from src.capital_market.macro.updates import update_macro
from src.capital_market.metrics import load_market_metrics
from src.capital_market.paths import resolve_project_path
from src.capital_market.render import generate_html
from src.capital_market.stock_names import apply_stock_names
from src.capital_market.repository import (
    get_pending_ashare_market_dates,
    init_db,
    upsert_ashare_market_record,
)
from src.capital_market.updates import (
    update_ashare_daily_market_data,
    update_index_daily_data,
    update_margin_balance,
    update_top_concentration,
)
from src.market_daily_info import fetch_ashare_stock_code_name_from_akshare

try:
    from config.consts import DB_PATH
except ImportError:
    DB_PATH = "data/market_data.sqlite"

try:
    from config.consts import DEFAULT_OUTPUT_DIR
except ImportError:
    DEFAULT_OUTPUT_DIR = "security_market_pulse"


def parse_args():
    parser = argparse.ArgumentParser(description="更新市场脉搏数据并生成交互式网页")
    parser.add_argument("--start-date", default=START_DATE, help="图表起始日期，格式 YYYY-MM-DD")
    parser.add_argument("--db-path", default=DB_PATH, help="SQLite 数据库路径")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="网页输出目录")
    parser.add_argument("--output-name", default="index.html", help="网页文件名")
    parser.add_argument("--skip-fetch", action="store_true", help="跳过网络抓取，只用本地缓存生成网页")
    parser.add_argument("--macro-only", action="store_true", help="仅更新和同步宏观数据，网页仍包含全部指标")
    parser.add_argument("--import-erp-csv", help="用已核验的乐咕乐股日频 CSV 补齐沪深300历史市盈率")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sync-feishu", action="store_true", help="生成网页后同步资本市场到飞书")
    group.add_argument("--preview-feishu", action="store_true", help="只比对飞书差异，跳过行情更新")
    args = parser.parse_args()
    if args.import_erp_csv and (args.preview_feishu or args.macro_only):
        parser.error("--import-erp-csv 不支持只读预览或仅更新宏观数据")
    return args


def setup_logging():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")


def validate_date(date_text: str) -> None:
    datetime.strptime(date_text, "%Y-%m-%d")


def build_dashboard_payload(conn: sqlite3.Connection, start_date: str, *, offline=False) -> dict:
    index_rows, positions, style = load_index_charts(conn, start_date)
    return {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "startDate": start_date,
        "indexDeviation": index_rows,
        "macroMonthly": load_monthly(conn, start_date),
        "marketMetrics": {
            "indices": positions,
            "style": style,
            "equityPremium": load_equity_premium(conn, start_date),
            "market": load_market_metrics(conn, start_date),
        },
        "shanghaiChiNextCloseSpread": load_shanghai_chinext_close_spread_data(conn, start_date),
        "turnover": load_turnover_chart_data(conn, start_date),
        "margin": load_margin_chart_data(conn, start_date),
        "topConcentration": load_top_concentration_data(
            conn, start_date, str if offline else fetch_ashare_stock_code_name_from_akshare
        ),
    }


def main():
    args = parse_args()
    if args.preview_feishu:
        args.skip_fetch = True
    setup_logging()
    validate_date(args.start_date)
    if args.preview_feishu:
        db_uri = resolve_project_path(args.db_path).as_uri() + "?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        conn.row_factory = sqlite3.Row
    else:
        conn = init_db(args.db_path)
    try:
        if not args.skip_fetch:
            update_macro(conn, args.start_date)
        if not args.skip_fetch and not args.macro_only:
            update_ashare_daily_market_data(conn, args.start_date)
            update_top_concentration(conn, args.start_date)
            update_margin_balance(conn)
            update_index_daily_data(conn)
            update_equity_premium(conn)
        if args.import_erp_csv:
            count = import_equity_pe(conn, resolve_project_path(args.import_erp_csv))
            logging.info("沪深300日频 PE 回填 %s 条", count)
        payload = build_dashboard_payload(conn, args.start_date, offline=True)
        if not args.preview_feishu:
            apply_stock_names(
                payload, resolve_project_path(args.db_path).with_suffix(".names.json"),
                None if args.skip_fetch or args.macro_only else fetch_ashare_stock_code_name_from_akshare,
            )
            output_path = generate_html(payload, args.output_dir, args.output_name)
            print(output_path)
        if args.sync_feishu or args.preview_feishu:
            from src.capital_market.feishu import sync

            sync(conn, payload, dry_run=args.preview_feishu, macro_only=args.macro_only)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
