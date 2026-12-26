"""Local name cache for the CLI. Keep provider calls out of offline rendering."""

import json
from pathlib import Path


def apply_stock_names(payload: dict, path: Path, lookup=None):
    names = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    stocks = [stock for table in payload["topConcentration"]["recentTables"]
              for stock in table["stocks"]]
    if lookup and stocks:
        for code in sorted({stock["tsCode"] for stock in stocks}):
            name = lookup(code)
            if name and name != code:
                names[code] = name
        if names:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(names, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    for stock in stocks:
        stock["name"] = names.get(stock["tsCode"], stock["name"])
