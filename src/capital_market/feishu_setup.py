"""Provision missing tables and trend charts in a dedicated Feishu Base."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from .feishu import Base, encode
from .feishu_tables import (
    CONCENTRATION, DATE, HS300, INDICES, MARGIN, MARKET, RATIO, SPREAD, TURNOVER,
    field_schema, table_columns,
)
from .paths import resolve_project_path


def chart_config(table, field, start):
    return {
        "table_name": table,
        "series": [{"field_name": field, "rollup": "MAX"}],
        "group_by": [{"field_name": DATE, "mode": "integrated",
                      "sort": {"type": "group", "order": "asc"}}],
        "filter": {"conjunction": "and", "conditions": [
            {"field_name": DATE, "operator": "isGreater", "value": ["ExactDate", start - 86400000]},
            {"field_name": field, "operator": "isNotEmpty"},
        ]},
    }


def provision(base, start_date):
    start = int(datetime.strptime(start_date, "%Y-%m-%d").replace(
        tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000)
    tables = {t["name"] for t in base.call("table-list")["tables"]}
    boards = {b["name"]: b["dashboard_id"] for b in base.call("dashboard-list")["items"]}
    columns = table_columns()
    for table, name, metrics in [
        (MARKET, "沪深市场趋势", [TURNOVER, HS300, MARGIN, RATIO, CONCENTRATION, SPREAD]),
        (INDICES, "指数MA60偏离度", [f for f in columns[INDICES] if f.endswith("偏离度")]),
    ]:
        if table not in tables:
            fields = [field_schema(column) for column in columns[table]]
            base.call("table-create", "--name", table, "--fields", encode(fields))
        actual = base.call("field-list", "--table-id", table)["fields"]
        if set(columns[table]) - {field["name"] for field in actual}:
            raise ValueError(f"{table} 缺少字段")
        if name not in boards:
            dashboard = base.call("dashboard-create", "--name", name)["dashboard"]
            boards[name] = dashboard["dashboard_id"]
        args = ["--dashboard-id", boards[name]]
        blocks = base.call("dashboard-block-list", *args, "--page-size", "100")["items"]
        for index, field in enumerate(metrics):
            title = field if table == MARKET else field.replace("偏离度", " · MA60 偏离度")
            if any(block["name"] == title for block in blocks):
                continue
            position = {"x": index % 2 * 6, "y": index // 2 * 4, "w": 6, "h": 4}
            base.call("dashboard-block-create", *args, "--name", title, "--type", "line",
                      "--data-config", encode(chart_config(table, field, start)),
                      "--position", encode(position))
            print(name, title, flush=True)


if __name__ == "__main__":
    config = json.loads(resolve_project_path("data/feishu.json").read_text(encoding="utf-8"))
    provision(Base(config["base_token"]), config.get("chart_start", "2026-01-01"))
