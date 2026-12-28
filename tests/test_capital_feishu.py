import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from src import security_market_pulse as capital
from src.capital_market.feishu import Base, changes
from src.capital_market.feishu_setup import add_index_fields, provision
from src.capital_market.feishu_tables import (
    CHINA_10Y_YIELD, CONCENTRATION, DATE, HS300_PE_TTM, INDICES, MARKET, RATIO, SPREAD, TURNOVER,
    field_schema, project_tables, table_columns,
)
from tests.test_payload_contract import seed_ashare_rows, seed_index_rows


class CapitalFeishuTest(unittest.TestCase):
    def test_projection_uses_dashboard_values_without_fetching_names(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            conn = capital.init_db(str(Path(tmpdir) / "market.sqlite"))
            self.addCleanup(conn.close)
            seed_ashare_rows(conn)
            seed_index_rows(conn)
            conn.execute("DELETE FROM index_daily_data WHERE index_code = 'sh000000'")
            with patch.object(capital, "fetch_ashare_stock_code_name_from_akshare") as lookup:
                payload = capital.build_dashboard_payload(conn, "2024-01-01", offline=True)
                lookup.assert_not_called()
            tables = project_tables(conn, payload)
            latest = tables[MARKET]["2024-03-10"]
            self.assertEqual(latest[TURNOVER], payload["turnover"][-1]["totalAmount100m"])
            self.assertEqual(latest[RATIO], 0.01)
            self.assertEqual(latest[CONCENTRATION], 0.25)
            self.assertEqual(latest[SPREAD], 0)
            first = tables[INDICES]["2024-01-01"]
            self.assertEqual(first["沪深300收盘"], 3000)
            self.assertNotIn("沪深300MA60", first)
            self.assertEqual(tables[INDICES]["2024-02-29"]["沪深300MA60"], 3029.5)

    def test_daily_pe_and_bond_yield_are_independent_and_use_percentage_points(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            conn = capital.init_db(str(Path(tmpdir) / "market.sqlite"))
            self.addCleanup(conn.close)
            seed_index_rows(conn)
            conn.executemany("INSERT INTO equity_premium_daily VALUES (?, ?, ?)", [
                ("2024-01-01", 12.66, 1.5456),
                ("2024-01-02", None, 1.5497),
                ("2024-01-03", 12.65, None),
            ])
            payload = capital.build_dashboard_payload(conn, "2024-01-01", offline=True)
            tables = project_tables(conn, payload)
            rows = tables[MARKET]
            self.assertEqual(rows["2024-01-01"][CHINA_10Y_YIELD], 1.5456)
            self.assertEqual(rows["2024-01-01"][HS300_PE_TTM], 12.66)
            self.assertNotIn(HS300_PE_TTM, rows["2024-01-02"])
            self.assertNotIn(CHINA_10Y_YIELD, rows["2024-01-03"])
            self.assertNotIn(HS300_PE_TTM, tables[INDICES]["2024-01-01"])
            self.assertEqual(field_schema(CHINA_10Y_YIELD)["style"], {"type": "plain", "precision": 4})

    def test_setup_extends_market_with_only_two_valuation_fields(self):
        base = Base("test")
        columns = table_columns()[MARKET]
        fields = [field_schema(name) for name in columns]
        with patch.object(base, "call", side_effect=[
            {"tables": [{"name": MARKET}]}, {"fields": fields[:-2]}, {}, {},
        ]) as request:
            provision(base, {MARKET: columns})
        self.assertEqual([call.kwargs["body"] for call in request.call_args_list[2:]],
                         [field_schema(HS300_PE_TTM), field_schema(CHINA_10Y_YIELD)])

    def test_merge_ignores_rounding_preserves_blanks_and_repairs_changes(self):
        local = {"2026-12-23": {"市值": 30098074551286.5, RATIO: None, SPREAD: 0},
                 "2026-12-24": {RATIO: None, TURNOVER: 12}}
        existing = {"2026-12-23": ("rec1", {"市值": 30098074551286.4, RATIO: 0.1, SPREAD: 2})}
        creates, updates = changes(local, existing)
        self.assertEqual(creates, [{DATE: "2026-12-24 00:00:00", TURNOVER: 12}])
        self.assertEqual(updates, {"rec1": {SPREAD: 0}})
        self.assertEqual(changes(local, {k: ("rec", v) for k, v in local.items()}), ([], {}))

    def test_paged_read_matches_names_and_rejects_duplicates(self):
        base = Base("test")
        fields = {"fields": [field_schema(DATE), field_schema(RATIO)]}
        page = {"data": [[0.42, "2026-12-23T00:00:00.000+08:00"]], "record_id_list": ["rec"],
                "fields": [RATIO, DATE], "has_more": False}
        with patch.object(base, "call", side_effect=[fields, page]):
            self.assertEqual(base.read_table(MARKET, [DATE, RATIO])["2026-12-23"][1][RATIO], 0.42)
        with patch.object(base, "call", side_effect=[fields, dict(page, has_more=True), page]):
            with self.assertRaisesRegex(ValueError, "日期重复"):
                base.read_table(MARKET, [DATE, RATIO])

    def test_setup_only_creates_missing_data_tables(self):
        columns = table_columns()
        self.assertEqual(len(columns[INDICES]), 43)
        self.assertTrue(field_schema(RATIO)["style"]["percentage"])
        base = Base("test")
        responses = [
            {"tables": [{"name": MARKET}]},
            {"fields": [field_schema(name) for name in columns[MARKET]]},
            {},
            {"fields": [field_schema(name) for name in columns[INDICES]]},
        ]
        with patch.object(base, "call", side_effect=responses) as request:
            provision(base)
        self.assertEqual(
            [call.args[0] for call in request.call_args_list],
            ["table-list", "field-list", "table-create", "field-list"],
        )
        self.assertEqual(request.call_args_list[2].args[2], INDICES)

    def test_extend_index_fields_is_additive_and_repeatable(self):
        base = Base("test")
        names = table_columns()[INDICES]
        fields = [field_schema(name) for name in names]
        with patch.object(base, "call", side_effect=[
            {"fields": fields[:-1]}, {}, {"fields": fields},
        ]) as request:
            add_index_fields(base)
            add_index_fields(base)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(request.call_args_list[1].args, ("field-create", "--table-id", INDICES))
        self.assertEqual(request.call_args_list[1].kwargs["body"], fields[-1])
        self.assertTrue(fields[-1]["style"]["percentage"])

    def test_stock_name_cache_survives_unavailable_provider(self):
        from src.capital_market.stock_names import apply_stock_names

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "stocks.names.json"
            stock = {"tsCode": "000001.SZ", "name": "000001.SZ"}
            payload = {"topConcentration": {"recentTables": [{"stocks": [stock]}]}}
            apply_stock_names(payload, path, lambda code: "测试股票")
            stock["name"] = stock["tsCode"]
            apply_stock_names(payload, path)
            self.assertEqual(stock["name"], "测试股票")
            apply_stock_names(payload, path, lambda code: "")
            self.assertEqual(stock["name"], "测试股票")

    def test_preview_never_fetches_renders_or_writes_to_base(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "market.sqlite"
            conn = capital.init_db(str(path))
            seed_ashare_rows(conn)
            conn.close()
            config = Path(tmpdir) / "feishu.json"
            config.write_text('{"base_token":"test"}', encoding="utf-8")
            args = ["capital", "--preview-feishu", "--db-path", str(path)]
            with ExitStack() as stack:
                stack.enter_context(patch("sys.argv", args))
                stack.enter_context(patch("src.capital_market.feishu.resolve_project_path", return_value=config))
                read = stack.enter_context(patch.object(Base, "read_table", return_value={}))
                write = stack.enter_context(patch.object(Base, "call"))
                render = stack.enter_context(patch.object(capital, "generate_html"))
                fetch = stack.enter_context(patch.object(capital, "update_ashare_daily_market_data"))
                capital.main()
            self.assertEqual(read.call_count, 2)
            write.assert_not_called()
            render.assert_not_called()
            fetch.assert_not_called()
