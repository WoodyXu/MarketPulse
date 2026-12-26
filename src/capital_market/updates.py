import json
import logging
import sqlite3
import time
from typing import Optional

from config.index_code import index_dict
from src.market_daily_info import (
    REQUEST_SLEEP_SECONDS,
    fetch_index_full_from_akshare,
    fetch_index_full_from_fred,
    fetch_sh_sz_daily_stock_info_from_tushare,
    fetch_sh_daily_float_mv_amount_from_sse_official,
    fetch_sh_sz_daily_float_mv_amount_from_tushare,
    fetch_sh_sz_full_margin_balance_from_akshare,
    fetch_sz_daily_float_mv_amount_from_szse_official,
    get_tushare_pro,
)

from .repository import (
    get_existing_ashare_record,
    get_pending_ashare_market_dates,
    get_pending_top_concentration_dates,
    upsert_ashare_market_record,
    upsert_index_daily_records,
    upsert_margin_balances,
    upsert_top_concentration_record,
)

LOGGER = logging.getLogger(__name__)


def coalesce_with_existing(record: dict, existing: Optional[dict], fields: list) -> dict:
    if not existing:
        return record
    merged = dict(record)
    for field in fields:
        if merged.get(field) is None:
            merged[field] = existing.get(field)
    return merged


def fetch_ashare_market_record(trade_date: str, tushare_pro) -> dict:
    tushare_market_info = fetch_sh_sz_daily_float_mv_amount_from_tushare(trade_date, tushare_pro)
    sh_info = (tushare_market_info or {}).get("SH")
    sz_info = (tushare_market_info or {}).get("SZ")

    if sh_info is None or sh_info.get("amount_yuan") is None or sh_info.get("float_mv_yuan") is None:
        fallback = fetch_sh_daily_float_mv_amount_from_sse_official(trade_date)
        sh_info = merge_market_info(sh_info, fallback)

    if sz_info is None or sz_info.get("amount_yuan") is None or sz_info.get("float_mv_yuan") is None:
        fallback = fetch_sz_daily_float_mv_amount_from_szse_official(trade_date)
        sz_info = merge_market_info(sz_info, fallback)

    return {
        "trade_date": trade_date,
        "sse_amount_yuan": sh_info.get("amount_yuan") if sh_info else None,
        "szse_amount_yuan": sz_info.get("amount_yuan") if sz_info else None,
        "sse_circulating_market_cap_yuan": sh_info.get("float_mv_yuan") if sh_info else None,
        "szse_circulating_market_cap_yuan": sz_info.get("float_mv_yuan") if sz_info else None,
    }


def merge_market_info(primary, fallback):
    if primary is None:
        return fallback
    if fallback is None:
        return primary
    merged = dict(primary)
    for key in ["amount_yuan", "float_mv_yuan"]:
        if merged.get(key) is None:
            merged[key] = fallback.get(key)
    return merged


def update_ashare_daily_market_data(conn: sqlite3.Connection, start_date: str) -> tuple[int, int]:
    pending_dates = get_pending_ashare_market_dates(conn, start_date)
    if not pending_dates:
        LOGGER.info("沪深成交额和流通市值无待更新日期")
        return 0, 0

    LOGGER.info("待更新沪深成交额和流通市值日期数：%s", len(pending_dates))
    tushare_pro = get_tushare_pro()
    updated_count = 0
    skipped_count = 0
    for trade_date in pending_dates:
        existing = get_existing_ashare_record(conn, trade_date)
        fetched = fetch_ashare_market_record(trade_date, tushare_pro)
        merged = coalesce_with_existing(
            fetched,
            existing,
            [
                "sse_amount_yuan",
                "szse_amount_yuan",
                "sse_circulating_market_cap_yuan",
                "szse_circulating_market_cap_yuan",
            ],
        )
        if upsert_ashare_market_record(conn, merged):
            updated_count += 1
            conn.commit()
        else:
            skipped_count += 1
        time.sleep(REQUEST_SLEEP_SECONDS)

    LOGGER.info("沪深成交额和流通市值更新完成：写入 %s 条，跳过 %s 条", updated_count, skipped_count)
    return updated_count, skipped_count


def update_top_concentration(conn: sqlite3.Connection, start_date: str) -> tuple[int, int]:
    pending_dates = get_pending_top_concentration_dates(conn, start_date)
    if not pending_dates:
        LOGGER.info("Top5%% 成交集中度无待更新日期")
        return 0, 0

    LOGGER.info("待更新 Top5%% 成交集中度日期数：%s", len(pending_dates))
    tushare_pro = get_tushare_pro()
    updated_count = 0
    skipped_count = 0
    for trade_date in pending_dates:
        top5pct_amount_yuan, total_amount_yuan, top5_pct_chg = fetch_sh_sz_daily_stock_info_from_tushare(
            trade_date,
            tushare_pro,
        )
        top5pct_concentration = None
        if total_amount_yuan not in (None, 0) and top5pct_amount_yuan is not None:
            top5pct_concentration = top5pct_amount_yuan / total_amount_yuan
        record = {
            "trade_date": trade_date,
            "top5pct_concentration": top5pct_concentration,
            "top5_stocks": json.dumps(top5_pct_chg, ensure_ascii=False) if top5_pct_chg else None,
        }
        if upsert_top_concentration_record(conn, record):
            updated_count += 1
            conn.commit()
        else:
            skipped_count += 1
        time.sleep(REQUEST_SLEEP_SECONDS)

    LOGGER.info("Top5%% 成交集中度更新完成：写入 %s 条，跳过 %s 条", updated_count, skipped_count)
    return updated_count, skipped_count


def update_margin_balance(conn: sqlite3.Connection) -> int:
    margin_rows = fetch_sh_sz_full_margin_balance_from_akshare()
    count = upsert_margin_balances(conn, margin_rows)
    LOGGER.info("融资余额更新完成：写入 %s 条", count)
    return count


def update_index_daily_data(conn: sqlite3.Connection, *, indices=None) -> int:
    total_count = 0
    if indices is None:
        indices = index_dict
    for index_name, index_code in indices.items():
        try:
            if index_name.startswith("美股-"):
                records = fetch_index_full_from_fred(index_name, index_code)
            else:
                records = fetch_index_full_from_akshare(index_name, index_code)
        except Exception as exc:
            LOGGER.warning("%s (%s) 获取失败，保留本地缓存：%s", index_name, index_code, exc)
            continue
        count = upsert_index_daily_records(conn, records)
        conn.commit()
        total_count += count
        LOGGER.info("%s (%s) 指数数据写入 %s 条", index_name, index_code, count)
    return total_count
