"""Trailing indicators. Inputs are sorted by trading date, ratios are fractions."""

import sqlite3

import pandas as pd

YEAR = 250
FIVE_YEARS = 5 * YEAR


def five_year_percentile(values: pd.Series) -> pd.Series:
    """Rank today's observation within the full trailing window, averaging ties."""
    return values.rolling(FIVE_YEARS).rank(method="average", pct=True)


def price_metrics(close: pd.Series) -> pd.DataFrame:
    ma60 = close.rolling(60).mean()
    deviation = (close - ma60) / ma60.where(ma60 > 0)
    return pd.DataFrame({
        "ma60": ma60,
        "deviation": deviation,
        "percentile": five_year_percentile(deviation),
    })


def index_position(close: pd.Series) -> pd.DataFrame:
    year = close.rolling(YEAR)
    return pd.DataFrame({
        "drawdown1y": close / year.max() - 1,
        "drawdown3y": close / close.rolling(3 * YEAR).max() - 1,
        "gainFromLow": close / year.min() - 1,
    })


def style_metrics(small: pd.Series, large: pd.Series) -> pd.DataFrame:
    small, large = small.align(large, join="inner")
    ratio = (small / large.where(large > 0)).dropna()
    metrics = price_metrics(ratio)
    metrics["ratio"] = ratio
    return metrics


def market_metrics(history: pd.DataFrame) -> pd.DataFrame:
    amount = history["turnover"]
    cap = history["market_cap"].where(history["market_cap"] > 0)
    balance = history["balance"]
    average = amount.rolling(60).mean()
    total = amount.rolling(20).sum()
    return pd.DataFrame({
        "intensity": amount / cap,
        "multiple": amount.rolling(5).mean() / average.where(average > 0),
        "leveragePercentile": five_year_percentile(balance / cap),
        "netFinancingRatio": balance.diff(20) / total.where(total > 0),
    })


def chart_columns(frame: pd.DataFrame, start_date: str) -> dict:
    """Keep nulls and dates aligned, without repeating field names for every point."""
    visible = frame.loc[start_date:].round(8)
    columns = visible.astype(object).where(visible.notna(), None).to_dict("list")
    return {"date": visible.index.tolist(), **columns}


def load_market_metrics(conn: sqlite3.Connection, start_date: str) -> dict:
    history = pd.read_sql_query(
        """
        SELECT trade_date, total_margin_balance_yuan AS balance,
               sse_amount_yuan + szse_amount_yuan AS turnover,
               sse_circulating_market_cap_yuan + szse_circulating_market_cap_yuan AS market_cap
        FROM ashare_daily_market_data
        ORDER BY trade_date
        """,
        conn, index_col="trade_date", dtype={"balance": float, "turnover": float, "market_cap": float},
    )
    return chart_columns(market_metrics(history), start_date)
