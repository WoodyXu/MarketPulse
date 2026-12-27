import json
import sqlite3

import pandas as pd

from config.index_code import index_dict
from .metrics import chart_columns, index_position, price_metrics, style_metrics

YUAN_PER_100M = 100_000_000
HS300_NAME = "A股-沪深300"
SHANGHAI_INDEX_NAME = "A股-上证指数"
CHINEXT_INDEX_NAME = "A股-创业板指"


def load_index_charts(conn: sqlite3.Connection, start_date: str) -> tuple[list[dict], dict, dict]:
    """Warm up rolling windows before slicing to the requested display period."""
    history = pd.read_sql_query(
        """
        SELECT index_name, trade_date, close
        FROM index_daily_data
        WHERE close > 0 AND data_status = 'complete'
        ORDER BY index_name, trade_date
        """,
        conn, index_col="trade_date",
    )
    prices = {name: group["close"] for name, group in history.groupby("index_name")}
    output = []
    positions = {}
    for name in dict.fromkeys([*index_dict, *prices]):
        if name not in prices:
            continue
        close = prices[name]
        metrics = price_metrics(close)
        position = index_position(close).assign(close=close, percentile=metrics["percentile"])
        positions[name] = chart_columns(position, start_date)
        metrics["close"] = close
        for row in metrics.loc[start_date:].dropna(subset=["deviation"]).itertuples():
            output.append({
                "date": row.Index,
                "series": name,
                "close": round(row.close, 4),
                "ma60": round(row.ma60, 4),
                "deviation": round(row.deviation, 6),
            })

    empty = pd.Series(dtype=float)
    style = style_metrics(prices.get("A股-中证1000", empty), prices.get(HS300_NAME, empty))
    return output, positions, chart_columns(style, start_date)


def load_shanghai_chinext_close_spread_data(
    conn: sqlite3.Connection,
    start_date: str,
) -> list[dict]:
    shanghai_code = index_dict.get(SHANGHAI_INDEX_NAME)
    chinext_code = index_dict.get(CHINEXT_INDEX_NAME)
    if not shanghai_code or not chinext_code:
        raise RuntimeError("未在 config/index_code.py 中找到上证指数或创业板指")

    rows = conn.execute(
        """
        SELECT
            shanghai.trade_date,
            shanghai.close AS shanghai_close,
            chinext.close AS chinext_close
        FROM index_daily_data shanghai
        INNER JOIN index_daily_data chinext
          ON chinext.trade_date = shanghai.trade_date
         AND chinext.index_code = ?
         AND chinext.close IS NOT NULL
         AND chinext.data_status = 'complete'
        WHERE shanghai.index_code = ?
          AND shanghai.trade_date >= ?
          AND shanghai.close IS NOT NULL
          AND shanghai.data_status = 'complete'
        ORDER BY shanghai.trade_date
        """,
        (chinext_code, shanghai_code, start_date),
    ).fetchall()
    return [
        {
            "date": row["trade_date"],
            "shanghaiClose": round(float(row["shanghai_close"]), 4),
            "chiNextClose": round(float(row["chinext_close"]), 4),
            "value": round(float(row["shanghai_close"]) - float(row["chinext_close"]), 4),
        }
        for row in rows
    ]


def load_turnover_chart_data(conn: sqlite3.Connection, start_date: str) -> list[dict]:
    hs300_code = index_dict.get(HS300_NAME)
    if not hs300_code:
        raise RuntimeError(f"未在 config/index_code.py 中找到 {HS300_NAME}")

    rows = conn.execute(
        """
        SELECT
            a.trade_date,
            a.sse_amount_yuan,
            a.szse_amount_yuan,
            i.close AS hs300_close
        FROM ashare_daily_market_data a
        LEFT JOIN index_daily_data i
          ON i.index_code = ?
         AND i.trade_date = a.trade_date
        WHERE a.trade_date >= ?
          AND a.sse_amount_yuan IS NOT NULL
          AND a.szse_amount_yuan IS NOT NULL
          AND i.close IS NOT NULL
        ORDER BY a.trade_date
        """,
        (hs300_code, start_date),
    ).fetchall()
    data = []
    for row in rows:
        total_amount = float(row["sse_amount_yuan"]) + float(row["szse_amount_yuan"])
        data.append(
            {
                "date": row["trade_date"],
                "totalAmount100m": round(total_amount / YUAN_PER_100M, 4),
                "hs300Close": round(float(row["hs300_close"]), 4),
            }
        )
    return data


def load_margin_chart_data(conn: sqlite3.Connection, start_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT
            trade_date,
            total_margin_balance_yuan,
            sse_circulating_market_cap_yuan,
            szse_circulating_market_cap_yuan
        FROM ashare_daily_market_data
        WHERE trade_date >= ?
          AND total_margin_balance_yuan IS NOT NULL
          AND sse_circulating_market_cap_yuan IS NOT NULL
          AND szse_circulating_market_cap_yuan IS NOT NULL
        ORDER BY trade_date
        """,
        (start_date,),
    ).fetchall()
    data = []
    for row in rows:
        total_market_cap = float(row["sse_circulating_market_cap_yuan"]) + float(
            row["szse_circulating_market_cap_yuan"]
        )
        if total_market_cap == 0:
            continue
        margin_balance = float(row["total_margin_balance_yuan"])
        data.append(
            {
                "date": row["trade_date"],
                "marginBalance100m": round(margin_balance / YUAN_PER_100M, 4),
                "marginToMarketCap": round(margin_balance / total_market_cap, 6),
            }
        )
    return data


def load_top_concentration_data(conn: sqlite3.Connection, start_date: str, stock_name_lookup) -> dict:
    rows = conn.execute(
        """
        SELECT trade_date, top5pct_concentration, top5_stocks
        FROM ashare_daily_market_data
        WHERE trade_date >= ?
          AND top5pct_concentration IS NOT NULL
        ORDER BY trade_date
        """,
        (start_date,),
    ).fetchall()

    chart = []
    recent_tables = []
    for row in rows:
        chart.append(
            {
                "date": row["trade_date"],
                "value": round(float(row["top5pct_concentration"]), 6),
            }
        )

    rows_with_stocks = [row for row in rows if row["top5_stocks"]]
    for row in reversed(rows_with_stocks[-5:]):
        try:
            stock_map = json.loads(row["top5_stocks"])
        except (TypeError, json.JSONDecodeError):
            stock_map = {}
        stocks = []
        for ts_code, values in stock_map.items():
            amount_yuan = None
            pct_chg = None
            if isinstance(values, list):
                amount_yuan = values[0] if len(values) > 0 else None
                pct_chg = values[1] if len(values) > 1 else None
            stock_name = stock_name_lookup(ts_code) or ts_code
            stocks.append(
                {
                    "tsCode": ts_code,
                    "name": stock_name,
                    "amountYuan": amount_yuan,
                    "pctChg": pct_chg,
                }
            )
        recent_tables.append({"date": row["trade_date"], "stocks": stocks})

    return {
        "chart": chart,
        "recentTables": recent_tables,
    }
