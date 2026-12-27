import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from config.index_code import index_dict
from src import security_market_pulse as capital
from src.capital_market import updates
from src.capital_market.feishu_tables import INDICES, project_tables
from src.market_daily_info import fetch_index_full_from_fred, normalize_index_daily_df


class CapitalIndicesTest(unittest.TestCase):
    @patch("src.market_daily_info.requests.get")
    def test_fred_skips_holidays_and_rejects_bad_responses(self, get):
        get.return_value.content = (
            b"observation_date,SP500\n2025-01-01,.\n2025-01-02,5000\n2025-01-03,\n"
        )
        records = fetch_index_full_from_fred("美股-标普500", "SP500")
        self.assertEqual(get.call_args.kwargs["params"], {"id": "SP500"})
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["trade_date"], "2025-01-02")
        self.assertIsNone(records[0]["open"])
        self.assertEqual(records[0]["data_source"], "FRED")
        for invalid in (b"2025-01-01,.", b"2025-01-01,inf", b"2025-01-01,1\n2025-01-01,2"):
            get.return_value.content = b"observation_date,SP500\n" + invalid
            with self.assertRaises(ValueError):
                fetch_index_full_from_fred("美股-标普500", "SP500")

    def test_order_and_independent_trading_days_in_html_and_feishu(self):
        with tempfile.TemporaryDirectory() as directory:
            conn = capital.init_db(str(Path(directory) / "test.sqlite"))
            self.addCleanup(conn.close)
            dates = pd.bdate_range("2025-01-01", periods=61)

            def rows(name, code):
                days = dates.delete(0 if code == "SP500" else 1)
                frame = pd.DataFrame({"date": days, "close": range(1, 61)})
                return normalize_index_daily_df(frame, name, code, name.split("-")[0], "test")

            with patch.object(updates, "fetch_index_full_from_fred", side_effect=rows) as fred, \
                    patch.object(updates, "fetch_index_full_from_akshare", side_effect=rows) as ak:
                updates.update_index_daily_data(conn)
                self.assertEqual([call.args[1] for call in fred.call_args_list], ["SP500", "NASDAQ100"])
                ak.assert_any_call("A股-中证1000", "sh000852")
                fred.side_effect = TimeoutError()
                updates.update_index_daily_data(conn, indices={"美股-标普500": "SP500"})

            payload = capital.build_dashboard_payload(conn, "2025-01-01", offline=True)
            path = capital.generate_html(payload, directory, "index.html")
            html = path.read_text(encoding="utf-8")
            index_renderer = html.split("function renderIndexCharts()")[1].split("function renderMarginChart()")[0]
            self.assertNotIn("chart-latest", index_renderer)
            self.assertIn("latestAnnotation: true", index_renderer)
            points = json.JSONDecoder().raw_decode(html.split("const payload = ")[1])[0]["indexDeviation"]
            self.assertEqual([point["series"] for point in points], list(index_dict))
            self.assertEqual([point["series"] for point in points[:4]],
                             ["A股-上证指数", "A股-沪深300", "A股-中证500", "A股-中证1000"])
            self.assertEqual([point["series"] for point in points[-4:]],
                             ["港股-恒生指数", "港股-恒生科技指数", "美股-标普500", "美股-纳斯达克100"])
            table = project_tables(conn, payload)[INDICES]
            self.assertNotIn("标普500收盘", table["2025-01-01"])
            self.assertEqual(table["2025-01-02"], {"标普500收盘": 1})
            latest = table[points[-1]["date"]]
            for label in ("中证1000", "标普500", "纳斯达克100"):
                self.assertEqual(latest[label + "MA60"], 30.5)
                self.assertEqual(latest[label + "偏离度"], round(60 / 30.5 - 1, 6))
