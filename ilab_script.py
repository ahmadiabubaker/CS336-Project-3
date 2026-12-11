"""Run one read-only PostgreSQL SELECT on iLab.

With no flags, the first argument is SQL and the output is a readable table.
The local app uses --json to receive the same result as structured data.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys


FORBIDDEN = {
    "ALTER", "ANALYZE", "CALL", "COMMENT", "COPY", "CREATE", "DELETE",
    "DO", "DROP", "EXECUTE", "GRANT", "INSERT", "INTO", "LOCK", "MERGE",
    "REFRESH", "REVOKE", "SET", "TRUNCATE", "UPDATE", "VACUUM",
}


def _mask_literals_and_comments(sql: str) -> str:
    """Replace quoted text and comments with spaces while keeping SQL tokens."""
    out = []
    i = 0
    state = "plain"
    while i < len(sql):
        ch = sql[i]
        next_ch = sql[i + 1] if i + 1 < len(sql) else ""
        if state == "plain":
            if ch == "'":
                state = "single"
                out.append(" ")
            elif ch == '"':
                state = "double"
                out.append(" ")
            elif ch == "-" and next_ch == "-":
                state = "line_comment"
                out.extend("  ")
                i += 1
            elif ch == "/" and next_ch == "*":
                state = "block_comment"
                out.extend("  ")
                i += 1
            else:
                out.append(ch)
        elif state in ("single", "double"):
            quote = "'" if state == "single" else '"'
            out.append(" ")
            if ch == quote:
                if next_ch == quote:
                    out.append(" ")
                    i += 1
                else:
                    state = "plain"
        elif state == "line_comment":
            out.append("\n" if ch == "\n" else " ")
            if ch == "\n":
                state = "plain"
        else:
            out.append(" ")
            if ch == "*" and next_ch == "/":
                out.append(" ")
                i += 1
                state = "plain"
        i += 1
    if state in ("single", "double", "block_comment"):
        raise ValueError("Unclosed SQL quote or comment")
    return "".join(out)


def validate_select(sql: str) -> str:
    """Accept exactly one SELECT (optionally WITH), without write statements."""
    sql = sql.strip()
    masked = _mask_literals_and_comments(sql)
    semicolons = [i for i, ch in enumerate(masked) if ch == ";"]
    if len(semicolons) > 1 or (semicolons and masked[semicolons[0] + 1 :].strip()):
        raise ValueError("Only one SQL statement is allowed")
    if semicolons:
        sql = sql[: semicolons[0]].rstrip()
        masked = masked[: semicolons[0]]
    words = re.findall(r"[A-Za-z_][A-Za-z_0-9]*", masked.upper())
    if not words or words[0] not in ("SELECT", "WITH"):
        raise ValueError("The query must begin with SELECT or WITH")
    if "SELECT" not in words:
        raise ValueError("WITH must lead to a SELECT query")
    blocked = FORBIDDEN.intersection(words)
    if blocked:
        raise ValueError(f"Forbidden SQL keyword: {sorted(blocked)[0]}")
    if "PRELIMINARY" in words or "APPLICATION_STEP2" in words or "APPLICATION_LOCATION_STEP2" in words:
        raise ValueError("Use the final normalized tables, not the staging tables")
    return sql


def run_query(sql: str, max_rows: int = 200, database: str | None = None,
              host: str | None = None) -> dict:
    sql = validate_select(sql)
    if not isinstance(max_rows, int) or isinstance(max_rows, bool) or max_rows < 1:
        raise ValueError("max_rows must be a positive integer")
    # Fetch one extra row to detect truncation. The newline before the closing
    # parenthesis keeps a trailing SQL -- comment from swallowing the wrapper.
    limited_sql = f"SELECT * FROM (\n{sql}\n) AS ilab_query LIMIT {max_rows + 1}"
    env = os.environ.copy()
    env["PGOPTIONS"] = (env.get("PGOPTIONS", "") +
                        " -c default_transaction_read_only=on -c statement_timeout=15000").strip()
    env["PGCONNECT_TIMEOUT"] = env.get("PGCONNECT_TIMEOUT", "8")
    if database:
        env["PGDATABASE"] = database
    env["PGHOST"] = host or env.get("PGHOST") or "postgres.cs.rutgers.edu"
    command = ["psql", "-X", "-w", "--csv", "-P", "footer=off",
               "-v", "ON_ERROR_STOP=1", "-c", limited_sql]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", env=env, timeout=25,
                                check=False)
    except FileNotFoundError as exc:
        raise RuntimeError("psql is unavailable on this iLab machine") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Database query timed out") from exc
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "psql rejected the query")
    if len(result.stdout) > 3_000_000:
        raise RuntimeError("Query returned too much data; ask for a count or narrower result")
    rows = list(csv.reader(io.StringIO(result.stdout)))
    if not rows:
        raise RuntimeError("The query returned no result columns")
    # psql --csv prints a NULL in a one-column result as a blank line, which
    # csv.reader turns into an empty row. Give such rows one empty value per column.
    width = len(rows[0])
    rows = [rows[0]] + [row if row else [""] * width for row in rows[1:]]
    returned_rows = rows[1:]
    truncated = len(returned_rows) > max_rows
    visible_rows = returned_rows[:max_rows]
    return {
        "columns": rows[0],
        "rows": visible_rows,
        "row_count": len(visible_rows),
        "truncated": truncated,
    }


def format_table(columns: list[str], rows: list[list[str]]) -> str:
    widths = [min(48, max([len(str(c)), *(len(str(row[i])) for row in rows)]))
              for i, c in enumerate(columns)]

    def line(values: list[str]) -> str:
        return " | ".join(str(value)[:width].ljust(width)
                          for value, width in zip(values, widths))

    return "\n".join([line(columns), "-+-".join("-" * n for n in widths),
                      *(line(row) for row in rows)])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="One PostgreSQL SELECT query")
    parser.add_argument("--json", action="store_true", help="Return structured JSON")
    parser.add_argument("--database", help="Database name; defaults to the iLab account name")
    parser.add_argument("--db-host", help="PostgreSQL host; defaults to postgres.cs.rutgers.edu")
    args = parser.parse_args()
    try:
        result = run_query(args.query, database=args.database, host=args.db_host)
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(format_table(result["columns"], result["rows"]))
        if result["truncated"]:
            print(f"(more than {result['row_count']} rows; showing the first {result['row_count']})")
        else:
            count = result["row_count"]
            print(f"({count} {'row' if count == 1 else 'rows'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
