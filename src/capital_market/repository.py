import sqlite3
from datetime import date, datetime, timedelta

from .macro.repository import init_macro
from .paths import resolve_project_path


def today_text() -> str:
    return date.today().strftime("%Y-%m-%d")


def iter_date_texts(start_text: str, end_text: str):
    current = datetime.strptime(start_text, "%Y-%m-%d").date()
    end = datetime.strptime(end_text, "%Y-%m-%d").date()
    while current <= end:
        yield current.strftime("%Y-%m-%d")
        current += timedelta(days=1)


def init_db(db_path: str) -> sqlite3.Connection:
    db_file = resolve_project_path(db_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ashare_daily_market_data (
            trade_date TEXT PRIMARY KEY,
            total_margin_balance_yuan REAL,
            sse_amount_yuan REAL,
            szse_amount_yuan REAL,
            sse_circulating_market_cap_yuan REAL,
            szse_circulating_market_cap_yuan REAL,
            top5pct_concentration REAL,
            top5_stocks TEXT,
            margin_updated_at TEXT,
            sse_updated_at TEXT,
            szse_updated_at TEXT,
            sse_market_cap_updated_at TEXT,
            szse_market_cap_updated_at TEXT,
            top5pct_concentration_updated_at TEXT,
            top5_stocks_updated_at TEXT
        )
        """
    )
    ensure_ashare_daily_market_data_columns(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_daily_data (
            index_name TEXT NOT NULL,
            index_code TEXT NOT NULL,
            market_type TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            open REAL,
            close REAL,
            high REAL,
            low REAL,
            volume REAL,
            amount REAL,
            data_source TEXT,
            data_status TEXT NOT NULL DEFAULT 'complete',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (index_code, trade_date)
        )
        """
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS equity_premium_daily (
            trade_date TEXT PRIMARY KEY,
            hs300_pe_ttm REAL,
            china_10y_yield_pct REAL
        )"""
    )
    init_macro(conn)
    conn.commit()
    return conn


def ensure_ashare_daily_market_data_columns(conn: sqlite3.Connection) -> None:
    existing_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(ashare_daily_market_data)").fetchall()
    }
    column_sql = {
        "top5pct_concentration": "ALTER TABLE ashare_daily_market_data ADD COLUMN top5pct_concentration REAL",
        "top5_stocks": "ALTER TABLE ashare_daily_market_data ADD COLUMN top5_stocks TEXT",
        "top5pct_concentration_updated_at": (
            "ALTER TABLE ashare_daily_market_data ADD COLUMN top5pct_concentration_updated_at TEXT"
        ),
        "top5_stocks_updated_at": "ALTER TABLE ashare_daily_market_data ADD COLUMN top5_stocks_updated_at TEXT",
    }
    for column, sql in column_sql.items():
        if column not in existing_columns:
            conn.execute(sql)


def get_pending_ashare_market_dates(conn: sqlite3.Connection, fallback_start_date: str) -> list[str]:
    null_rows = conn.execute(
        """
        SELECT trade_date
        FROM ashare_daily_market_data
        WHERE sse_amount_yuan IS NULL
           OR szse_amount_yuan IS NULL
           OR sse_circulating_market_cap_yuan IS NULL
           OR szse_circulating_market_cap_yuan IS NULL
        """
    ).fetchall()
    pending = {row["trade_date"] for row in null_rows}

    max_row = conn.execute("SELECT MAX(trade_date) AS max_trade_date FROM ashare_daily_market_data").fetchone()
    max_trade_date = max_row["max_trade_date"] if max_row else None
    if max_trade_date:
        next_day = (datetime.strptime(max_trade_date, "%Y-%m-%d").date() + timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        next_day = fallback_start_date

    today = today_text()
    if next_day <= today:
        pending.update(iter_date_texts(next_day, today))

    return sorted(pending)


def get_existing_ashare_record(conn: sqlite3.Connection, trade_date: str):
    row = conn.execute(
        "SELECT * FROM ashare_daily_market_data WHERE trade_date = ?",
        (trade_date,),
    ).fetchone()
    return dict(row) if row else None


def upsert_ashare_market_record(conn: sqlite3.Connection, record: dict) -> bool:
    fields = [
        "sse_amount_yuan",
        "szse_amount_yuan",
        "sse_circulating_market_cap_yuan",
        "szse_circulating_market_cap_yuan",
    ]
    if all(record.get(field) is None for field in fields):
        return False

    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO ashare_daily_market_data (
            trade_date, sse_amount_yuan, szse_amount_yuan,
            sse_circulating_market_cap_yuan, szse_circulating_market_cap_yuan,
            sse_updated_at, szse_updated_at,
            sse_market_cap_updated_at, szse_market_cap_updated_at
        )
        VALUES (
            :trade_date, :sse_amount_yuan, :szse_amount_yuan,
            :sse_circulating_market_cap_yuan, :szse_circulating_market_cap_yuan,
            :sse_updated_at, :szse_updated_at,
            :sse_market_cap_updated_at, :szse_market_cap_updated_at
        )
        ON CONFLICT(trade_date) DO UPDATE SET
            sse_amount_yuan = COALESCE(excluded.sse_amount_yuan, ashare_daily_market_data.sse_amount_yuan),
            szse_amount_yuan = COALESCE(excluded.szse_amount_yuan, ashare_daily_market_data.szse_amount_yuan),
            sse_circulating_market_cap_yuan = COALESCE(excluded.sse_circulating_market_cap_yuan, ashare_daily_market_data.sse_circulating_market_cap_yuan),
            szse_circulating_market_cap_yuan = COALESCE(excluded.szse_circulating_market_cap_yuan, ashare_daily_market_data.szse_circulating_market_cap_yuan),
            sse_updated_at = COALESCE(excluded.sse_updated_at, ashare_daily_market_data.sse_updated_at),
            szse_updated_at = COALESCE(excluded.szse_updated_at, ashare_daily_market_data.szse_updated_at),
            sse_market_cap_updated_at = COALESCE(excluded.sse_market_cap_updated_at, ashare_daily_market_data.sse_market_cap_updated_at),
            szse_market_cap_updated_at = COALESCE(excluded.szse_market_cap_updated_at, ashare_daily_market_data.szse_market_cap_updated_at)
        """,
        {
            **record,
            "sse_updated_at": now if record.get("sse_amount_yuan") is not None else None,
            "szse_updated_at": now if record.get("szse_amount_yuan") is not None else None,
            "sse_market_cap_updated_at": now if record.get("sse_circulating_market_cap_yuan") is not None else None,
            "szse_market_cap_updated_at": now if record.get("szse_circulating_market_cap_yuan") is not None else None,
        },
    )
    return True


def get_pending_top_concentration_dates(conn: sqlite3.Connection, fallback_start_date: str) -> list[str]:
    null_rows = conn.execute(
        """
        SELECT trade_date
        FROM ashare_daily_market_data
        WHERE trade_date >= ?
          AND top5pct_concentration IS NULL
        """,
        (fallback_start_date,),
    ).fetchall()
    pending = {row["trade_date"] for row in null_rows}

    max_row = conn.execute(
        """
        SELECT MAX(trade_date) AS max_trade_date
        FROM ashare_daily_market_data
        WHERE top5pct_concentration IS NOT NULL
        """
    ).fetchone()
    max_trade_date = max_row["max_trade_date"] if max_row else None
    if max_trade_date:
        next_day = (datetime.strptime(max_trade_date, "%Y-%m-%d").date() + timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        next_day = fallback_start_date

    today = today_text()
    if next_day <= today:
        pending.update(iter_date_texts(next_day, today))

    return sorted(date_text for date_text in pending if date_text >= fallback_start_date)


def upsert_top_concentration_record(conn: sqlite3.Connection, record: dict) -> bool:
    if record.get("top5pct_concentration") is None:
        return False

    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO ashare_daily_market_data (
            trade_date, top5pct_concentration, top5_stocks,
            top5pct_concentration_updated_at, top5_stocks_updated_at
        )
        VALUES (
            :trade_date, :top5pct_concentration, :top5_stocks,
            :top5pct_concentration_updated_at, :top5_stocks_updated_at
        )
        ON CONFLICT(trade_date) DO UPDATE SET
            top5pct_concentration = excluded.top5pct_concentration,
            top5_stocks = excluded.top5_stocks,
            top5pct_concentration_updated_at = excluded.top5pct_concentration_updated_at,
            top5_stocks_updated_at = excluded.top5_stocks_updated_at
        """,
        {
            **record,
            "top5pct_concentration_updated_at": now,
            "top5_stocks_updated_at": now,
        },
    )
    return True


def upsert_margin_balances(conn: sqlite3.Connection, margin_rows) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    count = 0
    for row in margin_rows:
        if row.get("total_margin_balance_yuan") is None:
            continue
        conn.execute(
            """
            INSERT INTO ashare_daily_market_data (
                trade_date, total_margin_balance_yuan, margin_updated_at
            )
            VALUES (
                :trade_date, :total_margin_balance_yuan, :margin_updated_at
            )
            ON CONFLICT(trade_date) DO UPDATE SET
                total_margin_balance_yuan = excluded.total_margin_balance_yuan,
                margin_updated_at = excluded.margin_updated_at
            """,
            {
                "trade_date": row["trade_date"],
                "total_margin_balance_yuan": row["total_margin_balance_yuan"],
                "margin_updated_at": now,
            },
        )
        count += 1
    conn.commit()
    return count


def upsert_index_daily_records(conn: sqlite3.Connection, records: list[dict]) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    count = 0
    for record in records:
        values = dict(record)
        values["created_at"] = now
        values["updated_at"] = now
        conn.execute(
            """
            INSERT INTO index_daily_data (
                index_name, index_code, market_type, trade_date,
                open, close, high, low, volume, amount,
                data_source, data_status, created_at, updated_at
            )
            VALUES (
                :index_name, :index_code, :market_type, :trade_date,
                :open, :close, :high, :low, :volume, :amount,
                :data_source, :data_status, :created_at, :updated_at
            )
            ON CONFLICT(index_code, trade_date) DO UPDATE SET
                index_name = excluded.index_name,
                market_type = excluded.market_type,
                open = excluded.open,
                close = excluded.close,
                high = excluded.high,
                low = excluded.low,
                volume = excluded.volume,
                amount = excluded.amount,
                data_source = excluded.data_source,
                data_status = excluded.data_status,
                updated_at = excluded.updated_at
            """,
            values,
        )
        count += 1
    return count
