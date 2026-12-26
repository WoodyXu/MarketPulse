"""Project the local capital dashboard into one row per trading day."""

import sqlite3

from config.index_code import index_dict

MARKET = "沪深每日数据"
INDICES = "指数每日数据"
DATE = "交易日期"
TURNOVER = "沪深成交额（亿元）"
MARGIN = "融资余额（亿元）"
RATIO = "融资余额占流通市值"
CONCENTRATION = "前5%成交集中度"
SPREAD = "上证指数－创业板指"
HS300 = "沪深300收盘"
STOCKS = "成交额前五（代码、元、涨跌幅%）"
SOURCE_FIELDS = {
    "沪市成交额（元）": "sse_amount_yuan",
    "深市成交额（元）": "szse_amount_yuan",
    "沪市流通市值（元）": "sse_circulating_market_cap_yuan",
    "深市流通市值（元）": "szse_circulating_market_cap_yuan",
    "融资余额（元）": "total_margin_balance_yuan",
    STOCKS: "top5_stocks",
}


def index_label(series):
    return series.split("-", 1)[-1].replace(" ", "")


def table_columns():
    market = [DATE, TURNOVER, HS300, MARGIN, RATIO, CONCENTRATION, SPREAD, *SOURCE_FIELDS]
    indices = [DATE]
    for series in index_dict:
        indices.extend(index_label(series) + suffix for suffix in ("收盘", "MA60", "偏离度"))
    return {MARKET: market, INDICES: indices}


def field_schema(name):
    if name == DATE:
        return {"name": name, "type": "datetime", "style": {"format": "yyyy-MM-dd"}}
    if name == STOCKS:
        return {"name": name, "type": "text"}
    percentage = name in (RATIO, CONCENTRATION) or name.endswith("偏离度")
    return {
        "name": name, "type": "number",
        "style": {"type": "plain", "precision": 2, "percentage": percentage,
                  "thousands_separator": not percentage},
    }


def project_tables(conn: sqlite3.Connection, payload: dict) -> dict:
    """Use the same start date and computed values as HTML, including MA60 warm-up."""
    start = payload["startDate"]
    market = {}
    for row in conn.execute(
        "SELECT * FROM ashare_daily_market_data WHERE trade_date >= ?", (start,)
    ):
        market[row["trade_date"]] = {key: row[field] for key, field in SOURCE_FIELDS.items()}

    for points, fields in [
        (payload["turnover"], {TURNOVER: "totalAmount100m", HS300: "hs300Close"}),
        (payload["margin"], {MARGIN: "marginBalance100m", RATIO: "marginToMarketCap"}),
        (payload["topConcentration"]["chart"], {CONCENTRATION: "value"}),
        (payload["shanghaiChiNextCloseSpread"], {SPREAD: "value"}),
    ]:
        for point in points:
            market.setdefault(point["date"], {}).update(
                {key: point[field] for key, field in fields.items()}
            )

    indices = {}
    for trade_date, series, close in conn.execute(
        """SELECT trade_date, index_name, close FROM index_daily_data
           WHERE trade_date >= ? AND data_status = 'complete' AND close IS NOT NULL""",
        (start,),
    ):
        indices.setdefault(trade_date, {})[index_label(series) + "收盘"] = round(close, 4)
    for point in payload["indexDeviation"]:
        label = index_label(point["series"])
        indices[point["date"]].update({
            label + "MA60": point["ma60"],
            label + "偏离度": point["deviation"],
        })
    return {MARKET: market, INDICES: indices}
