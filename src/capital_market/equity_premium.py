"""沪深300滚动盈利收益率与十年期国债收益率之差。"""

import csv
import logging
import math
import sqlite3
from datetime import date
from pathlib import Path

import akshare as ak
import pandas as pd
import requests

from .metrics import YEAR, chart_columns

TEN_YEARS = 10 * YEAR
MIN_SAMPLES = TEN_YEARS * 9 // 10


def hs300_sessions(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute(
        """SELECT trade_date FROM index_daily_data
           WHERE index_code = 'sh000300' AND close > 0 AND data_status = 'complete'
           ORDER BY trade_date"""
    )]


def import_equity_pe(conn: sqlite3.Connection, path: Path) -> int:
    """Validate the whole Legulegu archive before filling missing observations."""
    sessions = set(hs300_sessions(conn))
    records = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for line, row in enumerate(csv.DictReader(stream), 2):
            day = row.get("trade_date")
            try:
                pe = float(row.get("pe_ttm") or "")
            except ValueError as error:
                raise ValueError(f"第 {line} 行 PE 无效") from error
            if day not in sessions or day in records or not math.isfinite(pe) or pe <= 0:
                raise ValueError(f"第 {line} 行交易日缺失、重复或 PE 无效：{day}")
            if row.get("source") not in {"ShawnLee42/Legulegu", "MarketPulse/Legulegu"}:
                raise ValueError(f"第 {line} 行不是已核验的乐咕乐股来源")
            records[day] = pe
    if not records:
        raise ValueError("存档没有有效记录")
    with conn:
        cursor = conn.executemany(
            """INSERT INTO equity_premium_daily (trade_date, hs300_pe_ttm) VALUES (?, ?)
               ON CONFLICT(trade_date) DO UPDATE SET hs300_pe_ttm = excluded.hs300_pe_ttm
               WHERE hs300_pe_ttm IS NULL""",
            records.items(),
        )
    return cursor.rowcount


def fetch_hs300_pe() -> pd.DataFrame:
    try:
        return ak.stock_index_pe_lg(symbol="沪深300")
    except ValueError as error:
        if "unit 'ms'" not in str(error):
            raise

    # AKShare 1.18.19 expects timestamps. Legulegu now returns ISO dates.
    from akshare.stock_feature.stock_a_pe_and_pb import get_cookie_csrf, hash_code, py_mini_racer

    runtime = py_mini_racer.MiniRacer()
    runtime.eval(hash_code)
    response = requests.get(
        "https://legulegu.com/api/stockdata/index-basic-pe",
        params={"indexCode": "000300.SH", "token": runtime.call("hex", date.today().isoformat()).lower()},
        timeout=20,
        **get_cookie_csrf(url="https://legulegu.com/stockdata/sz50-ttm-lyr"),
    )
    response.raise_for_status()
    return pd.DataFrame(response.json()["data"]).rename(columns={"date": "日期", "addTtmPe": "滚动市盈率"})


def update_equity_premium(conn: sqlite3.Connection) -> None:
    sessions = hs300_sessions(conn)
    if not sessions:
        logging.warning("缺少沪深300交易日，跳过股权风险溢价更新")
        return
    # Both feeds return history. Merge independently so late releases can fill gaps.
    sources = (
        ("hs300_pe_ttm", "滚动市盈率", fetch_hs300_pe),
        ("china_10y_yield_pct", "中国国债收益率10年", ak.bond_zh_us_rate),
    )
    for column, label, fetch in sources:
        try:
            frame = fetch()
            dates = pd.to_datetime(frame["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            values = pd.to_numeric(frame[label], errors="coerce")
            valid = dates.isin(sessions) & values.gt(0) & values.lt(float("inf"))
            valid &= dates.le(date.today().isoformat())
            if not valid.any():
                raise ValueError("无有效记录")
        except Exception as error:
            logging.warning("无法更新%s，沿用缓存 (%s)", label, type(error).__name__)
            continue
        latest = dates[valid].max()
        if latest < sessions[-1]:
            logging.warning("%s 最新日期 %s 落后于沪深300交易日 %s", label, latest, sessions[-1])
        with conn:
            conn.executemany(
                f"""INSERT INTO equity_premium_daily (trade_date, {column}) VALUES (?, ?)
                    ON CONFLICT(trade_date) DO UPDATE SET {column} = excluded.{column}
                    WHERE {column} IS NOT excluded.{column}""",
                zip(dates[valid], values[valid].astype(float)),
            )


def load_equity_premium(conn: sqlite3.Connection, start_date: str) -> dict:
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='equity_premium_daily'"
    ).fetchone():
        return {"date": []}
    history = pd.read_sql_query(
        """SELECT i.trade_date, e.hs300_pe_ttm AS peTtm, e.china_10y_yield_pct AS bondYield
           FROM index_daily_data i
           LEFT JOIN equity_premium_daily e ON e.trade_date = i.trade_date
           WHERE i.index_code = 'sh000300' AND i.close > 0 AND i.data_status = 'complete'
           ORDER BY i.trade_date""",
        conn, index_col="trade_date", dtype={"peTtm": float, "bondYield": float},
    )
    history = history.where((history > 0) & (history < float("inf")))
    history["bondYield"] /= 100
    history["earningsYield"] = 1 / history["peTtm"]
    premium = history["premium"] = history["earningsYield"] - history["bondYield"]
    window = premium.rolling(TEN_YEARS, min_periods=MIN_SAMPLES)
    # Keep the window fixed in trading time even when some quotes are missing.
    full_window = premium.notna().cummax().rolling(TEN_YEARS).min().eq(1)
    history["premiumRank"] = window.rank(pct=True).where(full_window & premium.notna())
    history["sampleCount"] = window.count().where(full_window)
    return chart_columns(history, start_date)
