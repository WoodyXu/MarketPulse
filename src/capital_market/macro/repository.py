"""Store source percentages as published (7.1 means 7.1%), balances in 亿元."""

import math
from datetime import datetime

FIELDS = (
    "cpi_yoy", "ppi_yoy", "composite_pmi", "manufacturing_pmi", "non_manufacturing_pmi",
    "social_financing_100m", "m2_balance_100m", "m1_balance_100m",
    "social_financing_yoy", "m2_yoy", "m1_yoy",
)


def init_macro(conn):
    columns = ", ".join(f"{name} REAL" for name in FIELDS)
    conn.execute(f"CREATE TABLE IF NOT EXISTS macro_monthly (month TEXT PRIMARY KEY, {columns})")


def save_observations(conn, observations):
    """Merge sparse releases without erasing other providers' observations."""
    columns = ", ".join(FIELDS)
    placeholders = ", ".join("?" for _ in FIELDS)
    assignments = ", ".join(f"{name}=COALESCE(excluded.{name}, {name})" for name in FIELDS)
    sql = (f"INSERT INTO macro_monthly (month, {columns}) VALUES (?, {placeholders}) "
           f"ON CONFLICT(month) DO UPDATE SET {assignments}")
    with conn:
        for month, values in observations:
            if datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
                raise ValueError(f"月份格式错误 {month}")
            if values.keys() - set(FIELDS):
                raise ValueError("未知宏观指标")
            valid = {key: value for key, value in values.items()
                     if value is not None and math.isfinite(value)}
            if valid:
                conn.execute(sql, [month, *(valid.get(key) for key in FIELDS)])


def load_monthly(conn, start_date):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='macro_monthly'").fetchone():
        return []
    rows = []
    for record in conn.execute("SELECT * FROM macro_monthly WHERE month >= ? ORDER BY month",
                               (start_date[:7],)):
        row = dict(record)
        m1, m2 = row["m1_yoy"], row["m2_yoy"]
        row["m1_m2_spread"] = round(m1 - m2, 6) if None not in (m1, m2) else None
        rows.append(row)
    return rows
