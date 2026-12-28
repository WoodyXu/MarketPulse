"""Provision capital market data tables in a dedicated Feishu Base."""

import json

from .feishu import Base, encode
from .feishu_tables import DATE, INDICES, MARKET, VALUATION_FIELDS, field_schema, monthly_columns, table_columns
from .paths import resolve_project_path


def add_index_fields(base: Base) -> None:
    """Extend an existing date-keyed table without replacing any columns."""
    fields = base.call("field-list", "--table-id", INDICES)["fields"]
    types = {field["name"]: field["type"] for field in fields}
    columns = table_columns()[INDICES]
    if types.get(DATE) != "datetime" or any(
        name in types and types[name] != "number" for name in columns if name != DATE
    ):
        raise ValueError("指数每日数据字段类型不匹配")
    for name in columns:
        if name not in types:
            base.call("field-create", "--table-id", INDICES, body=field_schema(name))


def provision(base: Base, schemas=None) -> None:
    tables = {table["name"] for table in base.call("table-list")["tables"]}
    for table, columns in (schemas or table_columns()).items():
        if table not in tables:
            fields = [field_schema(column) for column in columns]
            base.call("table-create", "--name", table, "--fields", encode(fields))
        elif table == INDICES:
            add_index_fields(base)
        actual = base.call("field-list", "--table-id", table)["fields"]
        types = {field["name"]: field["type"] for field in actual}
        missing = set(columns) - types.keys()
        if table == MARKET and missing.issubset(VALUATION_FIELDS):
            for name in columns:
                if name in types and types[name] != field_schema(name)["type"]:
                    raise ValueError(f"{table} 字段类型不匹配：{name}")
            for name in VALUATION_FIELDS:
                if name in missing:
                    base.call("field-create", "--table-id", table, body=field_schema(name))
                    missing.remove(name)
        if missing:
            raise ValueError(f"{table} 缺少字段：{'、'.join(sorted(missing))}")


if __name__ == "__main__":
    config = json.loads(resolve_project_path("data/feishu.json").read_text(encoding="utf-8"))
    provision(Base(config["base_token"]), {**table_columns(), **monthly_columns()})
