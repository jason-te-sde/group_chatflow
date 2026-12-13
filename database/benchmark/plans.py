"""Write the psql script that records query plans (PROTOCOL.md, section 8).

Usage: python3 plans.py W_START W_END CASE:ARM:SCRIPT [CASE:ARM:SCRIPT ...] > plans_input.sql

For each statement of each pgbench script it emits:
  1. EXPLAIN (ANALYZE, BUFFERS, SETTINGS) with literal values (a custom plan);
  2. PREPARE, then EXPLAIN (ANALYZE, BUFFERS) EXECUTE under
     plan_cache_mode = force_generic_plan (the generic plan);
  3. a fresh PREPARE, ten EXECUTEs in auto mode, then the generic_plans / custom_plans counters
     from pg_prepared_statements, which show the plan the plan cache settled on.
"""

import re
import sys
from pathlib import Path

VARIABLE = re.compile(r"(?<!:):([a-z_]+)")

# Parameter types as PgJDBC sends them: setTimestamp, setString (varchar), setInt.
TYPES = {
    "w_start": "timestamptz",
    "w_end": "timestamptz",
    "room_id": "varchar",
    "user_id": "varchar",
    "top_n": "int",
    "limit_n": "int",
}
INTEGER_VARIABLES = {"top_n", "limit_n"}
AUTO_MODE_EXECUTIONS = 10


def split_statements(text):
    """Splits a pgbench script into its SQL statements, without the trailing semicolons."""
    statements, current = [], []
    for line in text.splitlines():
        if not line.strip() and not current:
            continue
        current.append(line)
        if line.rstrip().endswith(";"):
            statements.append("\n".join(current).rstrip()[:-1])
            current = []
    if any(line.strip() for line in current):
        raise ValueError("statement without a closing semicolon: " + " ".join(current).strip()[:60])
    return statements


def _literal(name, values):
    if name not in values:
        raise KeyError(f"no value for pgbench variable '{name}'")
    value = values[name]
    return value if name in INTEGER_VARIABLES else "'" + value.replace("'", "''") + "'"


def with_literals(statement, values):
    """Replaces each :variable with its value as a SQL literal."""
    return VARIABLE.sub(lambda m: _literal(m.group(1), values), statement)


def prepare(name, statement):
    """Returns (PREPARE text, variable names in parameter order)."""
    names = []

    def number(match):
        variable = match.group(1)
        if variable not in names:
            names.append(variable)
        return f"${names.index(variable) + 1}"

    body = VARIABLE.sub(number, statement)
    if not names:
        return f"PREPARE {name} AS {body}", names
    types = ", ".join(TYPES[n] for n in names)
    return f"PREPARE {name}({types}) AS {body}", names


def plans_script(entries, values):
    """Returns the psql input for a list of (case, arm, script text) entries."""
    out = ["\\pset pager off"]
    for case, arm, text in entries:
        for index, statement in enumerate(split_statements(text), start=1):
            name = f"{case}_{arm}_{index}"
            prepare_text, names = prepare(name, statement)
            args = ", ".join(_literal(n, values) for n in names)
            execute = f"EXECUTE {name}({args});" if names else f"EXECUTE {name};"
            out += [
                f"\\echo '=== {name}: custom plan'",
                f"EXPLAIN (ANALYZE, BUFFERS, SETTINGS) {with_literals(statement, values)};",
                f"\\echo '=== {name}: generic plan'",
                prepare_text + ";",
                "SET plan_cache_mode = force_generic_plan;",
                f"EXPLAIN (ANALYZE, BUFFERS) {execute}",
                "RESET plan_cache_mode;",
                f"DEALLOCATE {name};",
                prepare_text + ";",
                f"\\echo '=== {name}: plan cache choice after {AUTO_MODE_EXECUTIONS} executions'",
                "\\o /dev/null",
                *([execute] * AUTO_MODE_EXECUTIONS),
                "\\o",
                f"SELECT name, generic_plans, custom_plans FROM pg_prepared_statements WHERE name = '{name}';",
                f"DEALLOCATE {name};",
            ]
    return "\n".join(out) + "\n"


def main(argv):
    w_start, w_end, *specs = argv
    values = {"w_start": w_start, "w_end": w_end, "room_id": "1", "user_id": "1",
              "top_n": "5", "limit_n": "1000"}
    entries = []
    for spec in specs:
        case, arm, script = spec.split(":", 2)
        entries.append((case, arm, Path(script).read_text()))
    sys.stdout.write(plans_script(entries, values))


if __name__ == "__main__":
    main(sys.argv[1:])
