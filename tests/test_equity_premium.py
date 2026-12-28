import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.capital_market.equity_premium import import_equity_pe, load_equity_premium, update_equity_premium
from src.security_market_pulse import build_dashboard_payload, generate_html, init_db


class EquityPremiumTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.conn = init_db(str(Path(folder.name) / "market.sqlite"))
        self.addCleanup(self.conn.close)

    def add_sessions(self, dates):
        self.conn.executemany(
            """INSERT INTO index_daily_data
               (index_name, index_code, market_type, trade_date, close, created_at, updated_at)
               VALUES ('A股-沪深300', 'sh000300', 'A股', ?, 4000, '', '')""",
            [(day,) for day in dates],
        )
        self.conn.commit()

    def test_import_fills_only_missing_pe_and_is_atomic(self):
        self.add_sessions(["2025-01-02", "2025-01-03", "2025-01-06"])
        self.conn.execute("INSERT INTO equity_premium_daily VALUES ('2025-01-02', 12, 2)")
        self.conn.execute("INSERT INTO equity_premium_daily VALUES ('2025-01-03', NULL, 1.9)")
        self.conn.commit()
        path = Path(self.folder) / "history.csv"
        rows = ("trade_date,pe_ttm,source\n"
                "2025-01-02,20,MarketPulse/Legulegu\n"
                "2025-01-03,15,ShawnLee42/Legulegu\n"
                "2025-01-06,16,ShawnLee42/Legulegu\n")
        for bad in ("2025-01-04,10", "2025-01-06,10", "2025-01-06,nan"):
            path.write_text(rows + bad + ",ShawnLee42/Legulegu\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                import_equity_pe(self.conn, path)
            self.assertEqual(self.conn.execute("SELECT COUNT(hs300_pe_ttm) FROM equity_premium_daily").fetchone()[0], 1)
        path.write_text(rows, encoding="utf-8")
        self.assertEqual(import_equity_pe(self.conn, path), 2)
        self.assertEqual(import_equity_pe(self.conn, path), 0)
        data = load_equity_premium(self.conn, "2025-01-01")
        self.assertEqual(data["peTtm"], [12, 15, 16])
        self.assertEqual(data["bondYield"], [.02, .019, None])

    @patch("src.capital_market.equity_premium.ak.bond_zh_us_rate")
    @patch("src.capital_market.equity_premium.fetch_hs300_pe")
    def test_independent_updates_and_same_day_pairing(self, pe, bond):
        self.add_sessions(["2025-01-30", "2025-01-31", "2025-02-28", "2025-03-31"])
        pe.return_value = pd.DataFrame({
            "日期": ["2025-01-30", "2025-01-31", "2025-02-28", "2025-03-31"],
            "滚动市盈率": [10, 20, 0, 25],
        })
        bond.return_value = pd.DataFrame({
            "日期": ["2025-01-30", "2025-01-31", "2025-03-30"],
            "中国国债收益率10年": [2, 1.5, 2],
        })
        with self.assertLogs(level="WARNING") as logs:
            update_equity_premium(self.conn)
        self.assertIn("落后", "".join(logs.output))
        data = load_equity_premium(self.conn, "2025-01-01")
        self.assertEqual(data["date"], ["2025-01-30", "2025-01-31", "2025-02-28", "2025-03-31"])
        self.assertEqual(data["premium"], [0.08, 0.035, None, None])
        pe.side_effect = TimeoutError
        bond.return_value = pd.DataFrame({
            "日期": ["2025-01-31", "2025-03-31"], "中国国债收益率10年": [None, 1.8],
        })
        update_equity_premium(self.conn)
        payload = build_dashboard_payload(self.conn, "2025-01-01", offline=True)
        self.assertEqual(payload["marketMetrics"]["equityPremium"]["premium"], [0.08, 0.035, None, 0.022])
        json.dumps(payload, allow_nan=False)
        html = generate_html(payload, self.folder, "index.html").read_text(encoding="utf-8")
        self.assertIn('data-tab="premiumPanel"', html)
        self.assertIn("股权风险溢价十年分位", html)

    def test_ranking_uses_fixed_session_window_with_gaps_before_display_start(self):
        dates = pd.bdate_range("2010-01-01", periods=2501).strftime("%Y-%m-%d")
        self.add_sessions(dates)
        self.conn.executemany(
            "INSERT INTO equity_premium_daily VALUES (?, 20, 2)", [(day,) for day in dates[:2500]]
        )
        data = load_equity_premium(self.conn, dates[-3])
        self.assertIsNone(data["premiumRank"][0])
        self.assertAlmostEqual(data["premiumRank"][1], 1250.5 / 2500)
        self.assertIsNone(data["premiumRank"][2])
        self.conn.execute("DELETE FROM equity_premium_daily WHERE trade_date BETWEEN ? AND ?", (dates[1], dates[250]))
        data = load_equity_premium(self.conn, dates[-2])
        self.assertEqual(data["sampleCount"], [2250, 2249])
        self.assertAlmostEqual(data["premiumRank"][0], 1125.5 / 2250)
        self.conn.execute("DELETE FROM equity_premium_daily WHERE trade_date = ?", (dates[251],))
        self.assertIsNone(load_equity_premium(self.conn, dates[-2])["premiumRank"][0])

    def test_read_only_legacy_schema(self):
        self.conn.execute("DROP TABLE equity_premium_daily")
        self.conn.execute("PRAGMA query_only = ON")
        self.assertEqual(load_equity_premium(self.conn, "2010-01-01")["date"], [])
