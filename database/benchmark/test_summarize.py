"""Unit tests for summarize.py. Run: python3 -m unittest -v (from this folder)."""

import gzip
import json
import tempfile
import unittest
from pathlib import Path

import summarize

SUMMARY_TEXT = """\
pgbench (17.10 (Ubuntu 17.10-1.pgdg24.04+1))
transaction type: queries/per_minute_1h.before.sql
scaling factor: 1
query mode: prepared
number of clients: 20
number of threads: 4
maximum number of tries: 1
duration: 30 s
number of transactions actually processed: 1234
number of failed transactions: 0 (0.000%)
latency average = 486.331 ms
initial connection time = 41.002 ms
tps = 41.123456 (without initial connection time)
statement latencies in milliseconds and failures:
         0.512           0  SELECT date_trunc('minute', created_at) AS bucket, COUNT(*) AS cnt
        12.250           3  SELECT user_id AS id, COUNT(*) AS cnt
"""


def write_run(directory, name, latencies_us, failed=0, tps=10.0, loadavg="0.50 0.40 0.30 1/200 999"):
    """Writes one run's files the way run.sh lays them out."""
    out = SUMMARY_TEXT.replace(
        "number of transactions actually processed: 1234",
        f"number of transactions actually processed: {len(latencies_us)}",
    ).replace("tps = 41.123456", f"tps = {tps}").replace(
        "number of failed transactions: 0 (0.000%)",
        f"number of failed transactions: {failed} (0.000%)",
    )
    (directory / f"{name}.out").write_text(out)
    lines = [f"0 {i} {lat} 0 1700000000 {i}" for i, lat in enumerate(latencies_us)]
    lines += [f"0 {len(latencies_us) + i} failed 0 1700000001 0" for i in range(failed)]
    with gzip.open(directory / f"{name}.log.gz", "wt") as f:
        f.write("\n".join(lines) + "\n")
    (directory / f"{name}.loadavg").write_text(loadavg + "\n")


class PercentileTest(unittest.TestCase):
    def test_nearest_rank_picks_the_ceil_rank(self):
        values = list(range(1, 101))  # 1..100
        self.assertEqual(summarize.percentile(values, 50), 50)
        self.assertEqual(summarize.percentile(values, 95), 95)
        self.assertEqual(summarize.percentile(values, 99), 99)

    def test_nearest_rank_on_small_odd_sample(self):
        self.assertEqual(summarize.percentile([10, 20, 30], 50), 20)
        self.assertEqual(summarize.percentile([10, 20, 30], 99), 30)

    def test_unsorted_input_is_sorted_first(self):
        self.assertEqual(summarize.percentile([30, 10, 20], 50), 20)

    def test_empty_sample_is_rejected(self):
        with self.assertRaises(ValueError):
            summarize.percentile([], 50)


class ParseLogTest(unittest.TestCase):
    def test_reads_latency_column_and_counts_failures(self):
        text = "0 0 1500 0 1700000000 1\n3 7 2500 0 1700000000 2\n1 1 failed 0 1700000000 3\n"
        latencies, failed = summarize.parse_log(text)
        self.assertEqual(latencies, [1500, 2500])
        self.assertEqual(failed, 1)

    def test_skipped_transactions_count_as_failures(self):
        latencies, failed = summarize.parse_log("0 0 skipped 0 1700000000 1\n")
        self.assertEqual((latencies, failed), ([], 1))

    def test_blank_lines_are_ignored(self):
        self.assertEqual(summarize.parse_log("\n0 0 7 0 1 1\n\n"), ([7], 0))


class ParseSummaryTest(unittest.TestCase):
    def test_reads_counts_tps_and_statements(self):
        s = summarize.parse_summary(SUMMARY_TEXT)
        self.assertEqual(s["processed"], 1234)
        self.assertEqual(s["failed"], 0)
        self.assertAlmostEqual(s["tps"], 41.123456)
        self.assertEqual(len(s["statements"]), 2)
        self.assertAlmostEqual(s["statements"][1]["latency_ms"], 12.25)
        self.assertEqual(s["statements"][1]["failures"], 3)
        self.assertTrue(s["statements"][1]["sql"].startswith("SELECT user_id"))

    def test_missing_tps_line_is_an_error_that_names_the_field(self):
        with self.assertRaisesRegex(ValueError, "tps"):
            summarize.parse_summary(
                "number of transactions actually processed: 3\nnumber of failed transactions: 0 (0.000%)\n"
            )


class RunNameTest(unittest.TestCase):
    def test_splits_case_arm_concurrency_and_repeat(self):
        self.assertEqual(
            summarize.parse_run_name("top_users_24h__after__c20__r2"),
            ("top_users_24h", "after", 20, 2),
        )

    def test_rejects_a_name_without_four_parts(self):
        with self.assertRaisesRegex(ValueError, "warmup"):
            summarize.parse_run_name("warmup")


class SummarizeCaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pools_three_runs_and_takes_median_tps(self):
        for r, (lats, tps) in enumerate([([1000] * 40, 5.0), ([2000] * 40, 9.0), ([3000] * 40, 7.0)], start=1):
            write_run(self.dir, f"q__before__c1__r{r}", lats, tps=tps)
        result = summarize.summarize_dataset(self.dir)
        stats = result["q"]["before"]["1"]
        self.assertEqual(stats["n"], 120)
        self.assertEqual(stats["p50_ms"], 2.0)
        self.assertEqual(stats["p95_ms"], 3.0)
        self.assertEqual(stats["p99_ms"], 3.0)
        self.assertEqual(stats["median_run_p50_ms"], 2.0)
        self.assertEqual(stats["median_tps"], 7.0)
        self.assertEqual(stats["runs"], 3)
        self.assertEqual(stats["failed"], 0)

    def test_p99_is_withheld_below_one_hundred_samples(self):
        write_run(self.dir, "q__before__c1__r1", [1000] * 99)
        stats = summarize.summarize_dataset(self.dir)["q"]["before"]["1"]
        self.assertIsNone(stats["p99_ms"])
        self.assertEqual(stats["p95_ms"], 1.0)

    def test_failed_transactions_are_counted_and_mark_the_case_invalid(self):
        write_run(self.dir, "q__after__c20__r1", [1000] * 10, failed=2)
        stats = summarize.summarize_dataset(self.dir)["q"]["after"]["20"]
        self.assertEqual(stats["failed"], 2)
        self.assertFalse(stats["valid"])

    def test_clean_case_is_valid(self):
        write_run(self.dir, "q__after__c20__r1", [1000] * 10)
        self.assertTrue(summarize.summarize_dataset(self.dir)["q"]["after"]["20"]["valid"])

    def test_log_and_summary_counts_must_agree(self):
        write_run(self.dir, "q__after__c1__r1", [1000] * 10)
        (self.dir / "q__after__c1__r1.out").write_text(
            SUMMARY_TEXT.replace("processed: 1234", "processed: 11")
        )
        with self.assertRaisesRegex(ValueError, "q__after__c1__r1.*10.*11"):
            summarize.summarize_dataset(self.dir)

    def test_high_client_load_flags_the_run(self):
        write_run(self.dir, "q__after__c20__r1", [1000] * 10, loadavg="3.90 2.00 1.00 1/200 999")
        stats = summarize.summarize_dataset(self.dir)["q"]["after"]["20"]
        self.assertEqual(stats["flagged_runs"], ["q__after__c20__r1"])

    def test_normal_client_load_flags_nothing(self):
        write_run(self.dir, "q__after__c20__r1", [1000] * 10)
        self.assertEqual(summarize.summarize_dataset(self.dir)["q"]["after"]["20"]["flagged_runs"], [])

    def test_warmup_runs_are_not_counted(self):
        write_run(self.dir, "q__before__c1__r1", [1000] * 10)
        write_run(self.dir, "q__before__c1__warmup", [9_000_000] * 10)
        stats = summarize.summarize_dataset(self.dir)["q"]["before"]["1"]
        self.assertEqual(stats["n"], 10)
        self.assertEqual(stats["p95_ms"], 1.0)

    def test_per_statement_means_average_over_runs(self):
        write_run(self.dir, "q__before__c1__r1", [1000] * 10)
        stats = summarize.summarize_dataset(self.dir)["q"]["before"]["1"]
        self.assertEqual([round(s["latency_ms"], 3) for s in stats["statements"]], [0.512, 12.25])


class SpeedupTest(unittest.TestCase):
    def test_divides_before_by_after_for_each_statistic(self):
        before = {"p50_ms": 10.0, "p95_ms": 20.0, "p99_ms": None, "median_tps": 5.0}
        after = {"p50_ms": 2.0, "p95_ms": 4.0, "p99_ms": 1.0, "median_tps": 50.0}
        ratio = summarize.speedup(before, after)
        self.assertEqual(ratio["p50"], 5.0)
        self.assertEqual(ratio["p95"], 5.0)
        self.assertIsNone(ratio["p99"])
        self.assertEqual(ratio["tps"], 10.0)


class RenderTest(unittest.TestCase):
    def test_table_has_one_row_per_case_and_concurrency(self):
        stats = {"n": 120, "p50_ms": 2.0, "p95_ms": 3.0, "p99_ms": 3.0, "median_run_p50_ms": 2.0,
                 "median_tps": 7.0, "runs": 3, "failed": 0, "valid": True, "flagged_runs": [], "statements": []}
        summary = {"q": {"before": {"1": stats}, "after": {"1": dict(stats, p50_ms=1.0)}}}
        table = summarize.render_table(summary)
        rows = [line for line in table.splitlines() if line.startswith("| `q`")]
        self.assertEqual(len(rows), 1)
        self.assertIn("2.0", rows[0])
        self.assertIn("2.0x", rows[0])

    def test_missing_p99_renders_as_small_sample_note(self):
        stats = {"n": 30, "p50_ms": 2.0, "p95_ms": 3.0, "p99_ms": None, "median_run_p50_ms": 2.0,
                 "median_tps": 7.0, "runs": 3, "failed": 0, "valid": True, "flagged_runs": [], "statements": []}
        table = summarize.render_table({"q": {"before": {"1": stats}, "after": {"1": stats}}})
        self.assertIn("n < 100", table)


class MainTest(unittest.TestCase):
    def test_writes_summary_json_for_every_dataset_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "1x" / "runs"
            runs.mkdir(parents=True)
            write_run(runs, "q__before__c1__r1", [1000] * 10)
            write_run(runs, "q__after__c1__r1", [500] * 10)
            summarize.main([str(root)])
            data = json.loads((root / "summary.json").read_text())
            self.assertEqual(data["1x"]["cases"]["q"]["after"]["1"]["p50_ms"], 0.5)
            self.assertIn("| `q`", (root / "tables.md").read_text())

    def test_refresh_runs_are_summarized_apart_from_the_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "1x" / "runs").mkdir(parents=True)
            refresh = root / "1x" / "refresh"
            refresh.mkdir()
            write_run(refresh, "refresh__after__c1__r1", [4_000_000, 6_000_000, 5_000_000, 5_000_000, 5_000_000])
            summarize.main([str(root)])
            data = json.loads((root / "summary.json").read_text())
            self.assertEqual(data["1x"]["refresh"]["n"], 5)
            self.assertEqual(data["1x"]["refresh"]["p50_ms"], 5000.0)
            self.assertNotIn("refresh", data["1x"]["cases"])


if __name__ == "__main__":
    unittest.main()
