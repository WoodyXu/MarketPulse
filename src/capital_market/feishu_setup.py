"""Provision the two capital market data tables in a dedicated Feishu Base."""

import json

from .feishu import Base, encode
from .feishu_tables import field_schema, table_columns
from .paths import resolve_project_path


def provision(base: Base) -> None:
    tables = {table["name"] for table in base.call("table-list")["tables"]}
    for table, columns in table_columns().items():
        if table not in tables:
            fields = [field_schema(column) for column in columns]
            base.call("table-create", "--name", table, "--fields", encode(fields))
        actual = base.call("field-list", "--table-id", table)["fields"]
        missing = set(columns) - {field["name"] for field in actual}
        if missing:
            raise ValueError(f"{table} 缺少字段：{'、'.join(sorted(missing))}")


if __name__ == "__main__":
    config = json.loads(resolve_project_path("data/feishu.json").read_text(encoding="utf-8"))
    provision(Base(config["base_token"]))
