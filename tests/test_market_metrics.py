import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.capital_market.metrics import (
    five_year_percentile,
    index_position,
    market_metrics,
    style_metrics,
)
from src.security_market_pulse import build_dashboard_payload, generate_html, init_db


class MarketMetricsTest(unittest.TestCase):
    def test_percentile_requires_full_window_averages_ties_and_drops_oldest(self):
        ranks = five_year_percentile(pd.Series([0, 1] + [2] * 1247 + [1, 0]))
        self.assertTrue(ranks.iloc[:1249].isna().all())
        self.assertAlmostEqual(ranks.iloc[1249], 2.5 / 1250)
        self.assertAlmostEqual(ranks.iloc[1250], 1 / 1250)

    def test_trailing_extremes_use_current_close_and_expire(self):
        values = pd.Series([200] + [100] * 499 + [50, 120] + [90] * 249)
        positions = index_position(values)
        self.assertTrue(pd.isna(positions.iloc[248].drawdown1y))
        self.assertTrue(pd.isna(positions.iloc[748].drawdown3y))
        self.assertAlmostEqual(positions.iloc[749].drawdown3y, 90 / 200 - 1)
        self.assertAlmostEqual(positions.iloc[749].drawdown1y, 90 / 120 - 1)
        self.assertAlmostEqual(positions.iloc[749].gainFromLow, 90 / 50 - 1)
        self.assertAlmostEqual(positions.iloc[750].drawdown3y, 90 / 120 - 1)
        self.assertEqual(positions.iloc[750].gainFromLow, 0)

    def test_style_uses_common_sessions_and_ranks_deviation(self):
        large = pd.Series([2] * 1311)
        large.iloc[1] = 0
        small = pd.Series([4] * 1310 + [6]).drop(0)
        style = style_metrics(small, large)
        self.assertEqual(style.index[0], 2)
        self.assertTrue(pd.isna(style.iloc[58].deviation))
        self.assertTrue(pd.isna(style.iloc[-2].percentile))
        self.assertEqual(style.iloc[-1].ratio, 3)
        self.assertAlmostEqual(style.iloc[-1].deviation, 3 / (121 / 60) - 1)
        self.assertEqual(style.iloc[-1].percentile, 1)

    def test_financing_window_is_open_on_left_and_closed_on_right(self):
        history = pd.DataFrame({
            "balance": range(1251), "market_cap": 2000.0, "turnover": [10.0] * 1246 + [20.0] * 5,
        })
        result = market_metrics(history)
        self.assertAlmostEqual(result.iloc[-1].intensity, .01)
        self.assertAlmostEqual(result.iloc[-1].multiple, 20 / (650 / 60))
        self.assertEqual(result.iloc[-1].leveragePercentile, 1)
        self.assertAlmostEqual(result.iloc[-1].netFinancingRatio, 20 / 250)
        history.loc[1230, "turnover"] = None
        self.assertAlmostEqual(market_metrics(history).iloc[-1].netFinancingRatio, 20 / 250)
        history.loc[1231, "turnover"] = None
        history.loc[1250, "market_cap"] = 0
        self.assertTrue(market_metrics(history).iloc[-1].isna().all())
        history["turnover"] = 0
        self.assertTrue(market_metrics(history)["netFinancingRatio"].isna().all())
        self.assertTrue(market_metrics(history)["multiple"].isna().all())

    def test_dashboard_uses_history_before_start_date_and_keeps_nulls(self):
        with tempfile.TemporaryDirectory() as folder:
            conn = init_db(str(Path(folder) / "test.sqlite"))
            self.addCleanup(conn.close)
            dates = pd.bdate_range("2018-01-01", periods=1309).strftime("%Y-%m-%d").tolist()
            conn.executemany(
                """INSERT INTO index_daily_data
                   (index_name, index_code, market_type, trade_date, close, created_at, updated_at)
                   VALUES (?, ?, 'A股', ?, ?, '', '')""",
                [(name, code, day, i + 1 if code == "sh000852" else 100)
                 for name, code in [("A股-中证1000", "sh000852"), ("A股-沪深300", "sh000300")]
                 for i, day in enumerate(dates)],
            )
            conn.executemany(
                """INSERT INTO ashare_daily_market_data
                   (trade_date, total_margin_balance_yuan, sse_amount_yuan, szse_amount_yuan,
                    sse_circulating_market_cap_yuan, szse_circulating_market_cap_yuan)
                   VALUES (?, ?, 25, 75, 2000, 3000)""",
                [(day, i) for i, day in enumerate(dates[:-1])] + [(dates[-1], None)],
            )
            payload = build_dashboard_payload(conn, dates[-2], offline=True)
            metrics = payload["marketMetrics"]
            small = metrics["indices"]["A股-中证1000"]
            self.assertEqual(small["close"], [1308, 1309])
            self.assertEqual(small["date"], dates[-2:])
            self.assertEqual(small["percentile"], [None, 1 / 1250])
            self.assertEqual(metrics["style"]["ratio"], [13.08, 13.09])
            self.assertEqual(metrics["market"]["intensity"], [.02, .02])
            self.assertEqual(metrics["market"]["leveragePercentile"], [1, None])
            self.assertEqual(metrics["market"]["netFinancingRatio"], [.01, None])
            json.dumps(payload, allow_nan=False)
            html = generate_html(payload, folder, "index.html").read_text(encoding="utf-8")
            self.assertIn('>主流指数跟踪</button>', html)
            self.assertLess(html.index('["close", "收盘点位"'), html.index('["deviation", "MA60 偏离度"'))
            self.assertIn('draw("close")', html)
            self.assertNotIn("÷", html)
            self.assertIn('class="fraction"', html)
            self.assertIn('fractionNote("收盘价", "近60个交易日平均收盘价"', html)
            self.assertIn('percentileNote("风格偏离度"', html)
            self.assertIn('fractionNote("沪深成交金额5日均值", "沪深成交金额60日均值"', html)
            self.assertIn("低于1倍表示缩量", html)
            self.assertIn("越低则越清淡", html)
            for label in ("大小盘风格指数", "风格温度", "三年回撤", "偏离度五年分位", "单日市场成交强度",
                          "成交放大倍数", "融资杠杆率五年分位", "20日融资净增额占同期成交额比例"):
                self.assertIn(label, html)
