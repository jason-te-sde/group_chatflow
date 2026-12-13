"""Summarize the pgbench runs that run.sh writes.

Usage: python3 summarize.py RESULTS_DIR

RESULTS_DIR holds one folder per dataset (for example ``1x`` and ``10x``). Each
dataset folder has a ``runs`` folder with, per run, ``<name>.out`` (pgbench's
summary), ``<name>.log.gz`` (its per-transaction log) and ``<name>.loadavg``
(the client's /proc/loadavg after the run). A run name is
``<case>__<arm>__c<clients>__r<repeat>``; warmup runs end in ``__warmup`` and
are not counted.

A dataset folder may also hold a ``refresh`` folder with one run named
``refresh__after__c1__r1`` (PROTOCOL.md, section 9).

Writes RESULTS_DIR/summary.json and RESULTS_DIR/tables.md. Percentiles are
nearest-rank over all measured runs of a case pooled (PROTOCOL.md, section 7).
"""

import gzip
import json
import math
import re
import statistics
import sys
from pathlib import Path

MIN_SAMPLES_FOR_P99 = 100
LOAD_AVERAGE_LIMIT = 3.5
RUN_NAME = re.compile(r"^(?P<case>.+)__(?P<arm>before|after)__c(?P<clients>\d+)__r(?P<repeat>\d+)$")
STATEMENT_LINE = re.compile(r"^\s+(?P<latency>\d+\.\d+)\s+(?P<failures>\d+)\s+(?P<sql>\S.*)$")


def percentile(values, p):
    """Returns the nearest-rank p-th percentile: the ceil(p/100 * n)-th smallest value."""
    if not values:
        raise ValueError("percentile of an empty sample")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def parse_log(text):
    """Returns (latencies in microseconds, count of failed or skipped transactions)
    from a pgbench per-transaction log."""
    latencies = []
    failed = 0
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[2].isdigit():
            latencies.append(int(fields[2]))
        else:
            failed += 1
    return latencies, failed


def parse_summary(text):
    """Returns the transaction count, failures, tps and per-statement latencies
    from pgbench's stdout."""

    def field(pattern, name, cast):
        match = re.search(pattern, text, re.MULTILINE)
        if match is None:
            raise ValueError(f"pgbench summary has no '{name}' line")
        return cast(match.group(1))

    statements = []
    in_statements = False
    for line in text.splitlines():
        if line.startswith("statement latencies"):
            in_statements = True
            continue
        if in_statements:
            match = STATEMENT_LINE.match(line)
            if match:
                statements.append({
                    "latency_ms": float(match.group("latency")),
                    "failures": int(match.group("failures")),
                    "sql": match.group("sql").strip(),
                })
    return {
        "processed": field(r"^number of transactions actually processed: (\d+)", "processed", int),
        "failed": field(r"^number of failed transactions: (\d+)", "failed", int),
        "tps": field(r"^tps = ([\d.]+)", "tps", float),
        "statements": statements,
    }


def parse_run_name(name):
    """Splits a run name into (case, arm, clients, repeat)."""
    match = RUN_NAME.match(name)
    if match is None:
        raise ValueError(f"run name '{name}' is not <case>__<arm>__c<clients>__r<repeat>")
    return match.group("case"), match.group("arm"), int(match.group("clients")), int(match.group("repeat"))


def _read_run(directory, name):
    summary = parse_summary((directory / f"{name}.out").read_text())
    with gzip.open(directory / f"{name}.log.gz", "rt") as f:
        latencies, failed_in_log = parse_log(f.read())
    if len(latencies) != summary["processed"]:
        raise ValueError(
            f"{name}: the log has {len(latencies)} completed transactions "
            f"but pgbench reported {summary['processed']}"
        )
    load_average = float((directory / f"{name}.loadavg").read_text().split()[0])
    return summary, latencies, max(failed_in_log, summary["failed"]), load_average


def _case_stats(runs):
    pooled = [lat for run in runs for lat in run["latencies"]]
    failed = sum(run["failed"] for run in runs)
    n = len(pooled)
    ms = lambda us: round(us / 1000, 3)
    statements = []
    for index, first in enumerate(runs[0]["summary"]["statements"]):
        values = [run["summary"]["statements"][index]["latency_ms"] for run in runs]
        statements.append({"sql": first["sql"], "latency_ms": statistics.mean(values)})
    return {
        "runs": len(runs),
        "n": n,
        "p50_ms": ms(percentile(pooled, 50)) if n else None,
        "p95_ms": ms(percentile(pooled, 95)) if n else None,
        "p99_ms": ms(percentile(pooled, 99)) if n >= MIN_SAMPLES_FOR_P99 else None,
        "median_run_p50_ms": ms(statistics.median(percentile(r["latencies"], 50) for r in runs if r["latencies"]))
        if n else None,
        "median_tps": statistics.median(run["summary"]["tps"] for run in runs),
        "failed": failed,
        "valid": failed == 0,
        "flagged_runs": [run["name"] for run in runs if run["load_average"] > LOAD_AVERAGE_LIMIT],
        "statements": statements,
    }


def summarize_dataset(directory):
    """Returns {case: {arm: {clients: stats}}} for the measured runs in one folder."""
    directory = Path(directory)
    grouped = {}
    for out in sorted(directory.glob("*.out")):
        name = out.name[: -len(".out")]
        if name.endswith("__warmup"):
            continue
        case, arm, clients, _ = parse_run_name(name)
        summary, latencies, failed, load_average = _read_run(directory, name)
        grouped.setdefault(case, {}).setdefault(arm, {}).setdefault(str(clients), []).append({
            "name": name, "summary": summary, "latencies": latencies,
            "failed": failed, "load_average": load_average,
        })
    return {
        case: {arm: {clients: _case_stats(runs) for clients, runs in by_clients.items()}
               for arm, by_clients in by_arm.items()}
        for case, by_arm in grouped.items()
    }


def speedup(before, after):
    """Returns before/after for latency statistics and after/before for tps."""

    def ratio(a, b):
        return None if a is None or b is None or b == 0 else round(a / b, 1)

    return {
        "p50": ratio(before["p50_ms"], after["p50_ms"]),
        "p95": ratio(before["p95_ms"], after["p95_ms"]),
        "p99": ratio(before["p99_ms"], after["p99_ms"]),
        "tps": ratio(after["median_tps"], before["median_tps"]),
    }


def _fmt(value, small_sample=False):
    if value is None:
        return "n < 100" if small_sample else "-"
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 1:
        return f"{value:.1f}"
    return f"{value:.2f}"


def render_table(summary):
    """Renders one markdown table: one row per case and concurrency, both arms side by side."""
    lines = [
        "| Case | Clients | before p50 / p95 / p99 (ms) | after p50 / p95 / p99 (ms) | before tps | after tps | p50 speedup | tps gain |",
        "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for case, by_arm in summary.items():
        if "before" not in by_arm or "after" not in by_arm:
            continue
        for clients in sorted(by_arm["before"], key=int):
            b, a = by_arm["before"][clients], by_arm["after"].get(clients)
            if a is None:
                continue
            ratio = speedup(b, a)
            triple = lambda s: " / ".join([_fmt(s["p50_ms"]), _fmt(s["p95_ms"]), _fmt(s["p99_ms"], small_sample=True)])
            mark = "" if b["valid"] and a["valid"] and not b["flagged_runs"] and not a["flagged_runs"] else " (see notes)"
            lines.append(
                f"| `{case}`{mark} | {clients} | {triple(b)} | {triple(a)} | {_fmt(b['median_tps'])} | "
                f"{_fmt(a['median_tps'])} | {_fmt(ratio['p50'])}x | {_fmt(ratio['tps'])}x |"
            )
    return "\n".join(lines) + "\n"


def main(argv):
    root = Path(argv[0])
    summary = {}
    tables = []
    for dataset in sorted(p for p in root.iterdir() if (p / "runs").is_dir()):
        cases = summarize_dataset(dataset / "runs")
        summary[dataset.name] = {"cases": cases}
        if (dataset / "refresh").is_dir():
            summary[dataset.name]["refresh"] = summarize_dataset(dataset / "refresh")["refresh"]["after"]["1"]
        tables.append(f"### Dataset `{dataset.name}`\n\n" + render_table(cases))
    (root / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    (root / "tables.md").write_text("\n".join(tables))


if __name__ == "__main__":
    main(sys.argv[1:])
