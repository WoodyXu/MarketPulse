"""Monthly NBS releases and annual PBOC stock workbooks."""

import logging
import re
from io import BytesIO
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

LOGGER = logging.getLogger(__name__)
NBS = "https://www.stats.gov.cn/sj/zxfb/"
WORKBOOK = 'a[href$=".xls"], a[href$=".xlsx"]'
PBC = "https://www.pbc.gov.cn/diaochatongjisi/116219/116319/index.html"


def session():
    client = requests.Session()
    client.mount("https://", HTTPAdapter(max_retries=2))
    return client


def page(client, url):
    response = client.get(url, timeout=20)
    response.raise_for_status()
    return BeautifulSoup(response.content, "lxml", from_encoding="utf-8")


def compact(text):
    return "".join(text.split())


def composite_value(text):
    match = re.search(r"综合PMI产出指数为(\d{1,2}(?:\.\d+)?)[%％]", compact(text))
    if not match:
        raise ValueError("未找到综合PMI产出指数")
    return float(match[1])


def composite_pmi(wanted):
    pending = set(wanted)
    with session() as client:
        index = 0
        while pending:
            listing = page(client, urljoin(NBS, f"index_{index}.html" if index else ""))
            if not listing.select_one("a[href]"):
                LOGGER.warning("国家统计局数据发布列表暂不可用，第 %d 页", index + 1)
                return
            links = {}
            for link in listing.select("a[href]"):
                match = re.match(r"(\d{4})年(\d{1,2})月份?中国采购经理指数运行情况", compact(link.text))
                if match:
                    links[f"{match[1]}-{int(match[2]):02d}"] = urljoin(NBS, link["href"])
            for month, url in sorted(links.items(), reverse=True):
                if month < min(pending):
                    return
                if month in pending:
                    try:
                        value = composite_value(page(client, url).get_text())
                    except (ValueError, requests.RequestException) as exc:
                        LOGGER.warning("%s 综合PMI读取失败 %s", month, exc)
                        continue
                    yield month, {"composite_pmi": value}
                    pending.remove(month)
                    if not pending:
                        return
            count = re.search(r"createPageHTML\((\d+),", str(listing))
            index += 1
            if not count or index >= int(count[1]):
                return


def parse_stock(frame, year):
    labels = frame.iloc[:, 0].map(lambda value: compact(str(value)))
    if not labels.str.contains("单位[：:]万亿元").any():
        raise ValueError("社融存量表单位异常")
    stock = frame.loc[labels == "社会融资规模存量"].iloc[0]
    headings = frame.loc[frame.iloc[:, 1].astype(str).str.strip() == "存量"].index[0]
    dates = frame.loc[headings - 1]
    result = {}
    for column in range(1, len(stock), 2):
        if pd.isna(stock[column]):
            continue
        month = (column + 1) // 2
        # Excel can store October as the floating-point value YYYY.1.
        labels_for_month = {f"{year}.{month}", f"{year}.{month:02d}"}
        if month == 10:
            labels_for_month.add(f"{year}.1")
        if month > 12 or str(dates[column]).strip() not in labels_for_month:
            raise ValueError(f"社融月份异常 {dates[column]}")
        if "增速" not in str(frame.loc[headings, column + 1]):
            raise ValueError("社融增速列异常")
        result[f"{year}-{month:02d}"] = {
            "social_financing_100m": round(float(stock[column]) * 10000, 2),
            "social_financing_yoy": float(stock[column + 1]),
        }
    return result


def social_financing(years):
    with session() as client:
        annual = {compact(a.text): urljoin(PBC, a["href"]) for a in page(client, PBC).select("a[href]")}
        for year in sorted(years, reverse=True):
            try:
                url = annual[f"{year}年统计数据"]
                section = next(a for a in page(client, url).select("a[href]") if "社会融资规模" in a.text)
                url = urljoin(url, section["href"])
                row = next(
                    tr for tr in page(client, url).select("tr")
                    if "社会融资规模存量统计表" in compact(tr.text) and len(tr.select(WORKBOOK)) == 1
                )
                link = row.select_one(WORKBOOK)
                response = client.get(urljoin(url, link["href"]), timeout=25)
                response.raise_for_status()
                frame = pd.read_excel(BytesIO(response.content), header=None)
                yield from parse_stock(frame, year).items()
            except (StopIteration, ValueError, KeyError, IndexError, requests.RequestException) as exc:
                LOGGER.warning("%s 央行社融存量表读取失败 %s", year, exc)
