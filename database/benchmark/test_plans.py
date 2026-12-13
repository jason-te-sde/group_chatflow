"""Unit tests for plans.py, and the check that the benchmark SQL is the service's SQL."""

import re
import unittest
from pathlib import Path

import plans

HERE = Path(__file__).resolve().parent
SERVICE = HERE.parents[1] / "consumer-v3/src/main/java/edu/northeastern/cs6650/consumer/service/AnalyticsService.java"
VALUES = {"w_start": "2026-12-01T00:00:00+00:00", "w_end": "2026-12-01T01:00:00+00:00",
          "room_id": "1", "user_id": "1", "top_n": "5", "limit_n": "1000"}


class SplitTest(unittest.TestCase):
    def test_splits_on_semicolons_at_line_end(self):
        text = "SELECT 1\nFROM t;\nSELECT 2;\n"
        self.assertEqual(plans.split_statements(text), ["SELECT 1\nFROM t", "SELECT 2"])

    def test_unterminated_statement_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "SELECT 2"):
            plans.split_statements("SELECT 1;\nSELECT 2\n")

    def test_ignores_blank_lines_between_statements(self):
        self.assertEqual(plans.split_statements("\nSELECT 1;\n\n"), ["SELECT 1"])


class LiteralTest(unittest.TestCase):
    def test_quotes_strings_and_leaves_integers_bare(self):
        sql = plans.with_literals("WHERE a BETWEEN :w_start AND :w_end LIMIT :top_n", VALUES)
        self.assertEqual(
            sql, "WHERE a BETWEEN '2026-12-01T00:00:00+00:00' AND '2026-12-01T01:00:00+00:00' LIMIT 5"
        )

    def test_ids_are_quoted_because_the_columns_are_varchar(self):
        self.assertEqual(plans.with_literals("room_id = :room_id", VALUES), "room_id = '1'")

    def test_unknown_variable_is_an_error_naming_it(self):
        with self.assertRaisesRegex(KeyError, "w_middle"):
            plans.with_literals("x = :w_middle", VALUES)

    def test_postgres_casts_are_not_variables(self):
        self.assertEqual(plans.with_literals("x::text = :room_id", VALUES), "x::text = '1'")


class PrepareTest(unittest.TestCase):
    def test_numbers_variables_by_first_use_and_types_them(self):
        stmt = "SELECT 1 WHERE a BETWEEN :w_start AND :w_end AND b = :w_start LIMIT :top_n"
        prepare, names = plans.prepare("p1", stmt)
        self.assertEqual(
            prepare,
            "PREPARE p1(timestamptz, timestamptz, int) AS "
            "SELECT 1 WHERE a BETWEEN $1 AND $2 AND b = $1 LIMIT $3",
        )
        self.assertEqual(names, ["w_start", "w_end", "top_n"])

    def test_statement_without_variables_prepares_without_types(self):
        prepare, names = plans.prepare("p2", "SELECT 1")
        self.assertEqual((prepare, names), ("PREPARE p2 AS SELECT 1", []))


class ScriptTest(unittest.TestCase):
    def test_script_has_custom_generic_and_auto_mode_sections_per_statement(self):
        script = plans.plans_script([("case_a", "before", "SELECT 1 WHERE t < :w_end;\n")], VALUES)
        self.assertIn("EXPLAIN (ANALYZE, BUFFERS, SETTINGS) SELECT 1 WHERE t < '2026-12-01T01:00:00+00:00';", script)
        self.assertIn("PREPARE case_a_before_1(timestamptz) AS SELECT 1 WHERE t < $1;", script)
        self.assertIn("SET plan_cache_mode = force_generic_plan;", script)
        self.assertIn("EXPLAIN (ANALYZE, BUFFERS) EXECUTE case_a_before_1('2026-12-01T01:00:00+00:00');", script)
        self.assertEqual(script.count("EXECUTE case_a_before_1('2026-12-01T01:00:00+00:00');"), 11)
        self.assertIn("FROM pg_prepared_statements WHERE name = 'case_a_before_1';", script)
        self.assertIn("DEALLOCATE case_a_before_1;", script)

    def test_auto_mode_counters_start_from_a_fresh_prepare(self):
        script = plans.plans_script([("case_a", "before", "SELECT 1 WHERE t < :w_end;\n")], VALUES)
        prepare = "PREPARE case_a_before_1(timestamptz) AS SELECT 1 WHERE t < $1;"
        self.assertEqual(script.count(prepare), 2)
        self.assertEqual(script.count("DEALLOCATE case_a_before_1;"), 2)
        second = script.index(prepare, script.index(prepare) + 1)
        self.assertLess(script.index("RESET plan_cache_mode;"), second)


class SameSqlAsServiceTest(unittest.TestCase):
    """Every benchmark statement must appear in AnalyticsService.java with each ? replaced
    by a pgbench variable. The raw-table statements there are the fallbacks that ab1dd72
    kept unchanged from ae98e82 (the before arm)."""

    def normalize(self, sql):
        sql = re.sub(r"(?<!:):[a-z_]+", "?", sql)
        return " ".join(sql.split())

    def test_every_query_statement_is_in_the_service(self):
        java = " ".join(SERVICE.read_text().split())
        checked = 0
        for script in sorted((HERE / "queries").glob("*.sql")):
            if script.name == "refresh.sql":
                continue
            for stmt in plans.split_statements(script.read_text()):
                with self.subTest(script=script.name, stmt=stmt[:40]):
                    self.assertIn(self.normalize(stmt), java)
                checked += 1
        self.assertEqual(checked, 3 * 9 + 6)

    def test_refresh_script_is_the_body_of_refresh_analytics_views(self):
        views = (HERE.parent / "materialized_views.sql").read_text()
        for stmt in plans.split_statements((HERE / "queries/refresh.sql").read_text()):
            self.assertIn(stmt + ";", views)

    def test_checker_rejects_a_statement_that_differs(self):
        java = " ".join(SERVICE.read_text().split())
        self.assertNotIn(self.normalize("SELECT user_id AS id, COUNT(*) AS cnt FROM messages ORDER BY cnt"), java)


if __name__ == "__main__":
    unittest.main()
