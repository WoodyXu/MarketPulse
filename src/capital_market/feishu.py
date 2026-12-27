"""One-way, date-keyed synchronization using the signed-in Feishu CLI."""

import json
import logging
import math
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path

from .feishu_tables import DATE, field_schema, monthly_columns, project_monthly, project_tables, table_columns
from .paths import resolve_project_path

LOGGER = logging.getLogger(__name__)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Base:
    def __init__(self, token):
        if not token:
            raise ValueError("缺少飞书 base_token")
        self.token = token

    def call(self, command, *args, body=None):
        with tempfile.TemporaryDirectory() as directory:
            cmd = ["lark-cli", "base", "+" + command, "--as", "user", "--base-token", self.token, *args]
            if body is not None:
                Path(directory, "batch.json").write_text(encode(body), encoding="utf-8")
                cmd.extend(["--json", "@batch.json"])
            result = subprocess.run(cmd, cwd=directory, capture_output=True, text=True, timeout=120)
            if not result.stdout and not result.stderr.lstrip().startswith("{"):
                raise RuntimeError(f"{command} 失败，请检查 lark-cli 登录和网络。{result.stderr[:300]}")
            response = json.loads(result.stdout or result.stderr)
            if result.returncode or not response.get("ok"):
                raise RuntimeError(f"{command} 失败：{response.get('error')}")
            data = response["data"]
            if data.get("ignored_fields"):
                raise RuntimeError(f"{command} 存在未写入的字段：{data['ignored_fields']}")
            return data

    def read_table(self, table, columns):
        args = ["--table-id", table]
        fields = self.call("field-list", *args)["fields"]
        types = {field["name"]: field["type"] for field in fields}
        for column in columns:
            if types.get(column) != field_schema(column)["type"]:
                raise ValueError(f"{table} 缺少字段或字段类型变化：{column}")
        existing = {}
        offset = 0
        while True:
            page = self.call("record-list", *args, "--format", "json", "--limit", "200",
                             "--offset", str(offset))
            rows = page["data"]
            if len(rows) != len(page["record_id_list"]) or (not rows and page["has_more"]):
                raise ValueError(f"{table} 分页返回异常")
            for record_id, values in zip(page["record_id_list"], rows):
                record = dict(zip(page["fields"], values))
                day = date.fromisoformat(record[columns[0]][:10]).isoformat()
                if day in existing:
                    raise ValueError(f"{table} 日期重复：{day}")
                existing[day] = (record_id, record)
            if not page["has_more"]:
                return existing
            offset += len(rows)


def equivalent(old, new):
    # Base rounds very large yuan amounts to about 15 significant digits.
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        return math.isclose(old, new, rel_tol=1e-14)
    return old == new


def changes(local, existing, date_field=DATE):
    creates, updates = [], {}
    for day, values in sorted(local.items(), reverse=True):
        populated = {key: value for key, value in values.items() if value is not None}
        if day not in existing:
            creates.append({date_field: day + " 00:00:00", **populated})
        else:
            record_id, old = existing[day]
            patch = {k: v for k, v in populated.items() if not equivalent(old.get(k), v)}
            if patch:
                updates[record_id] = patch
    return creates, updates


def sync(conn, payload, config_path="data/feishu.json", dry_run=False, macro_only=False):
    config = json.loads(resolve_project_path(config_path).read_text(encoding="utf-8"))
    base = Base(config["base_token"])
    tables = {} if macro_only else project_tables(conn, payload)
    schemas = {} if macro_only else table_columns()
    if payload.get("macroMonthly"):
        tables.update(project_monthly(payload["macroMonthly"]))
        schemas.update(monthly_columns())
    for table, columns in schemas.items():
        existing = base.read_table(table, columns)
        creates, updates = changes(tables[table], existing, columns[0])
        LOGGER.info("%s 现有 %d，新增 %d，修订 %d", table, len(existing), len(creates), len(updates))
        if dry_run:
            LOGGER.info("涉及修订字段：%s", sorted({key for patch in updates.values() for key in patch}))
            continue
        write_changes(base, table, creates, updates)


def write_changes(base, table, creates, updates):
    for action, records in [("create", creates), ("update", list(updates.items()))]:
        for offset in range(0, len(records), 200):
            batch = records[offset:offset + 200]
            body = {"create_records": batch} if action == "create" else {"update_records": dict(batch)}
            result = base.call("record-batch-" + action, "--table-id", table, body=body)
            if action == "create" and len(result.get("record_id_list", [])) != len(batch):
                raise RuntimeError(f"{table} 请核对批次写入数量：{list(result)}")
            LOGGER.info("%s %s %d/%d", table, action, offset + len(batch), len(records))
            time.sleep(0.6)
