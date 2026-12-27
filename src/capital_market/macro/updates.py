"""Refresh independent monthly series and retry gaps in official history."""

import logging
from datetime import date, datetime, timedelta

import akshare as ak
import pandas as pd

from .official import composite_pmi, social_financing
from .repository import save_observations

LOGGER = logging.getLogger(__name__)
AK_FIELDS = {
    "macro_china_cpi": {"全国-同比增长": "cpi_yoy"},
    "macro_china_ppi": {"当月同比增长": "ppi_yoy"},
    "macro_china_pmi": {"制造业-指数": "manufacturing_pmi", "非制造业-指数": "non_manufacturing_pmi"},
    "macro_china_money_supply": {
        "货币和准货币(M2)-数量(亿元)": "m2_balance_100m", "货币(M1)-数量(亿元)": "m1_balance_100m",
        "货币和准货币(M2)-同比增长": "m2_yoy", "货币(M1)-同比增长": "m1_yoy",
    },
}


def ak_rows(api, start_month):
    fields = AK_FIELDS[api]
    frame = getattr(ak, api)()
    for record in frame.to_dict("records"):
        month = datetime.strptime(record["月份"], "%Y年%m月份").strftime("%Y-%m")
        if month >= start_month:
            yield month, {key: float(record[column]) for column, key in fields.items()
                          if pd.notna(record[column])}


def official_requests(conn, start, today):
    previous = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    current = today.strftime("%Y-%m")
    cached = {row["month"]: row for row in conn.execute("SELECT * FROM macro_monthly")}
    months = [f"{year}-{month:02d}" for year in range(max(2016, int(start[:4])), today.year + 1)
              for month in range(1, 13) if start <= f"{year}-{month:02d}" <= current]
    pmi = {m for m in months if m >= "2022-01" and
           (m >= previous or m not in cached or cached[m]["composite_pmi"] is None)}
    years = {int(m[:4]) for m in months if m >= previous or m not in cached
             or cached[m]["social_financing_100m"] is None or cached[m]["social_financing_yoy"] is None}
    return pmi, years


def update_macro(conn, start_date):
    today = date.today()
    current = today.strftime("%Y-%m")
    start = start_date[:7]
    pmi, years = official_requests(conn, start, today)
    sources = {api: ak_rows(api, start) for api in AK_FIELDS}
    if pmi:
        sources["国家统计局综合PMI"] = composite_pmi(pmi)
    if years:
        sources["央行社融存量"] = social_financing(years)
    for name, observations in sources.items():
        rows = []
        try:
            for month, values in observations:
                if start <= month <= current and values:
                    rows.append((month, values))
        except Exception as exc:
            LOGGER.warning("%s 抓取失败，保留缓存：%s", name, exc)
        if not rows:
            LOGGER.warning("%s 未返回数据，保留缓存", name)
            continue
        save_observations(conn, rows)
        LOGGER.info("%s 更新 %d 个月，最新 %s", name, len(rows), max(m for m, _ in rows))
