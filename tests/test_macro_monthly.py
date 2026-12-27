import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src import security_market_pulse as capital
from src.capital_market.feishu import Base, changes, sync
from src.capital_market.feishu_tables import MONTH, monthly_columns, project_monthly
from src.capital_market.macro import updates
from src.capital_market.macro.official import composite_value, parse_stock
from src.capital_market.macro.repository import load_monthly, save_observations


class MonthlyMacroTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.conn = capital.init_db(str(self.root / "market.sqlite"))
        self.addCleanup(self.conn.close)

    def test_sparse_revisions_and_spread(self):
        save_observations(self.conn, [
            ("2025-11", {"cpi_yoy": 1}),
            ("2026-01", {"m1_yoy": 0}),
            ("2026-02", {"cpi_yoy": 0, "m1_yoy": 4.1, "m2_yoy": 7.1}),
            ("2026-02", {"cpi_yoy": float("nan"), "m1_yoy": 4.2, "ppi_yoy": -1}),
        ])
        one, two = load_monthly(self.conn, "2026-01-15")
        self.assertIsNone(one["m1_m2_spread"])
        self.assertEqual(two["m1_m2_spread"], -2.9)
        self.assertEqual(two["cpi_yoy"], 0)
        self.assertEqual(two["ppi_yoy"], -1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM macro_monthly").fetchone()[0], 3)

    def test_legacy_read_only_payload_and_html(self):
        with sqlite3.connect(":memory:") as legacy:
            self.assertEqual(load_monthly(legacy, "2010-01-01"), [])
        save_observations(self.conn, [("2026-01", {"m1_yoy": 0, "m2_yoy": 7})])
        payload = capital.build_dashboard_payload(self.conn, "2026-01-01", offline=True)
        self.assertEqual(payload["macroMonthly"][0]["m1_m2_spread"], -7)
        html = capital.generate_html(payload, str(self.root), "index.html").read_text()
        self.assertIn('data-tab="macroPanel"', html)
        self.assertIn('draw("pmi"', html)
        self.assertIn('"m1_m2_spread": -7', html)

    def test_official_source_labels_units_and_missing_month(self):
        self.assertEqual(composite_value("制造业PMI为49.4%，综合 PMI 产出指数为 50.0％"), 50)
        with self.assertRaises(ValueError):
            composite_value("制造业PMI为50%")
        frame = pd.DataFrame([
            ["单位：万亿元人民币", None, None, None, None],
            [None, "2026.1", None, "2026.2", None],
            ["项目", "存量", "增速（%）", "存量", "增速（%）"],
            ["社会融资规模存量", 449.11, 8.2, None, None],
        ])
        self.assertEqual(parse_stock(frame, 2026), {
            "2026-01": {"social_financing_100m": 4491100, "social_financing_yoy": 8.2}
        })
        with self.assertRaises(ValueError):
            parse_stock(frame, 2025)
        frame.iloc[0, 0] = "单位：亿元人民币"
        with self.assertRaises(ValueError):
            parse_stock(frame, 2026)

    def test_provider_failure_does_not_erase_cache_or_block_other_sources(self):
        save_observations(self.conn, [("2024-01", {"ppi_yoy": -1.2})])
        frame = pd.DataFrame([{"月份": "2024年01月份", "全国-同比增长": 0}])
        with patch.dict(updates.AK_FIELDS, {k: updates.AK_FIELDS[k] for k in
                        ("macro_china_cpi", "macro_china_ppi")}, clear=True), \
                patch.object(updates.ak, "macro_china_cpi", return_value=frame), \
                patch.object(updates.ak, "macro_china_ppi", side_effect=TimeoutError), \
                patch.object(updates, "social_financing", return_value=[]), \
                patch.object(updates, "composite_pmi", return_value=[("2024-01", {"composite_pmi": 50})]):
            updates.update_macro(self.conn, "2024-01-01")
        row, = load_monthly(self.conn, "2024-01-01")
        self.assertEqual((row["cpi_yoy"], row["ppi_yoy"], row["composite_pmi"]), (0, -1.2, 50))

    def test_refresh_retries_historical_gaps_and_recent_revisions(self):
        save_observations(self.conn, [
            (f"2025-{month:02d}", {"composite_pmi": 50, "social_financing_100m": 10,
                                  "social_financing_yoy": 0}) for month in range(1, 13)
        ])
        pmi, years = updates.official_requests(self.conn, "2025-01", date(2026, 2, 20))
        self.assertEqual(years, {2026})
        self.assertEqual(pmi, {"2026-01", "2026-02"})
        self.conn.execute("DELETE FROM macro_monthly WHERE month='2025-05'")
        pmi, years = updates.official_requests(self.conn, "2025-01", date(2026, 2, 20))
        self.assertEqual(years, {2025, 2026})
        self.assertIn("2025-05", pmi)

    def test_monthly_projection_and_repeat_sync(self):
        save_observations(self.conn, [
            ("2026-01", {"cpi_yoy": 0, "manufacturing_pmi": 49.4}),
            ("2026-02", {"social_financing_100m": 4514000, "m1_yoy": 4.2, "m2_yoy": 7.1}),
        ])
        rows = load_monthly(self.conn, "2026-01-01")
        tables = project_monthly(rows)
        self.assertEqual(list(tables["价格指数"]), ["2026-01-01"])
        self.assertEqual(list(tables["金融数据"]), ["2026-02-01"])
        self.assertEqual(tables["金融数据"]["2026-02-01"]["M1−M2剪刀差（百分点）"], -2.9)
        created, _ = changes(tables["价格指数"], {}, MONTH)
        self.assertEqual(created, [{MONTH: "2026-01-01 00:00:00", "CPI同比（%）": 0, "制造业PMI": 49.4}])
        config = self.root / "feishu.json"
        config.write_text(json.dumps({"base_token": "test"}))
        existing = [{day: ("record", values) for day, values in tables[name].items()}
                    for name in monthly_columns()]
        with patch.object(Base, "read_table", side_effect=existing), patch.object(Base, "call") as write:
            sync(self.conn, {"macroMonthly": rows}, config, macro_only=True)
            write.assert_not_called()
