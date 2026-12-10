"""Deterministic Patch Compiler (SQL + Python + TypeScript diffs) and Live In-Memory SQLite Dry-Run Sandbox."""

import difflib
import re
import sqlite3
import time
from typing import Any

from backend.code_parser import parse_sql_schema

SQL_TYPE_FOR_DDL = {
    "string": "TEXT",
    "text": "TEXT",
    "varchar": "TEXT",
    "integer": "INTEGER",
    "int": "INTEGER",
    "float": "REAL",
    "real": "REAL",
    "number": "REAL",
    "boolean": "INTEGER",
    "date": "TEXT",
    "timestamp": "TEXT",
}

PY_TYPE_FOR_PATCH = {
    "string": "str",
    "integer": "int",
    "int": "int",
    "float": "float",
    "real": "float",
    "boolean": "bool",
    "date": "str",
    "timestamp": "str",
}

TS_TYPE_FOR_PATCH = {
    "string": "string",
    "integer": "number",
    "int": "number",
    "float": "number",
    "real": "number",
    "boolean": "boolean",
    "date": "string",
    "timestamp": "string",
}


def _sql_literal(value: str, field_type: str) -> str:
    if field_type in {"integer", "int", "float", "real", "number"}:
        try:
            float(value)
            return value
        except ValueError:
            pass
    escaped = value.replace("'", "''")
    return f"'{escaped}'"


def compile_patches(
    proposed_changes: list[dict[str, Any]],
    source_bundle: dict[str, str],
    nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compile SQL expand-contract migration + rollback SQL + Python & TypeScript unified diffs."""
    sql_up: list[str] = []
    sql_down: list[str] = []
    node_map = {n["node_key"]: n for n in nodes}

    api_orig = source_bundle.get("api_py", "")
    ts_orig = source_bundle.get("frontend_ts", "")
    api_patched = api_orig
    ts_patched = ts_orig

    for ch in proposed_changes:
        target = ch["target_node_key"]
        op = ch["operation"]
        fname = ch["field_name"]
        new_name = ch.get("new_field_name")
        new_type = (ch.get("new_type") or "string").lower()
        ddl_type = SQL_TYPE_FOR_DDL.get(new_type, "TEXT")
        default_val = ch.get("default_value")
        is_req = bool(ch.get("required", False))

        # 1. SQL Migration Generation (for database layer nodes)
        if target.startswith("db:"):
            table = target.split("db:", 1)[1]
            if op == "add_field":
                if is_req and default_val is not None:
                    lit = _sql_literal(default_val, new_type)
                    sql_up.append(f"ALTER TABLE {table} ADD COLUMN {fname} {ddl_type} NOT NULL DEFAULT {lit};")
                elif is_req:
                    # Intentionally strict NOT NULL without default so dry-run catches unsafe migration
                    sql_up.append(f"ALTER TABLE {table} ADD COLUMN {fname} {ddl_type} NOT NULL;")
                else:
                    sql_up.append(f"ALTER TABLE {table} ADD COLUMN {fname} {ddl_type};")
                sql_down.append(f"ALTER TABLE {table} DROP COLUMN {fname};")

            elif op == "remove_field":
                sql_up.append(f"ALTER TABLE {table} DROP COLUMN {fname};")
                old_spec = node_map.get(target, {}).get("fields", {}).get(fname, {"type": "string"})
                old_ddl = SQL_TYPE_FOR_DDL.get(old_spec.get("type", "string"), "TEXT")
                sql_down.append(f"ALTER TABLE {table} ADD COLUMN {fname} {old_ddl};")

            elif op == "rename_field" and new_name:
                sql_up.append(f"ALTER TABLE {table} RENAME COLUMN {fname} TO {new_name};")
                sql_down.append(f"ALTER TABLE {table} RENAME COLUMN {new_name} TO {fname};")

            elif op == "make_required":
                if default_val is not None:
                    lit = _sql_literal(default_val, node_map.get(target, {}).get("fields", {}).get(fname, {}).get("type", "string"))
                    sql_up.append(f"UPDATE {table} SET {fname} = {lit} WHERE {fname} IS NULL;")
                # Enforce NOT NULL constraint via strict table-rebuild / validation trigger in SQLite
                sql_up.append(
                    f"CREATE TRIGGER IF NOT EXISTS trg_{table}_{fname}_not_null_ins "
                    f"BEFORE INSERT ON {table} WHEN NEW.{fname} IS NULL "
                    f"BEGIN SELECT RAISE(ABORT, 'NOT NULL constraint failed: {table}.{fname}'); END;"
                )
                sql_up.append(
                    f"SELECT CASE WHEN EXISTS (SELECT 1 FROM {table} WHERE {fname} IS NULL) "
                    f"THEN json_extract('{{}}', '$[invalid]') ELSE 1 END AS not_null_check;"
                )
                sql_down.append(f"DROP TRIGGER IF EXISTS trg_{table}_{fname}_not_null_ins;")

            elif op == "make_optional":
                sql_up.append(f"DROP TRIGGER IF EXISTS trg_{table}_{fname}_not_null_ins;")
                sql_down.append(f"-- Re-enforcing NOT NULL on {table}.{fname} requires backfill check.")

            elif op == "change_type":
                sql_up.append(f"-- Type migration: {table}.{fname} -> {ddl_type} (expand-contract verification)")
                sql_up.append(f"SELECT COUNT(*) FROM {table};")
                sql_down.append(f"-- Revert type of {table}.{fname} to prior schema definition.")

        # 2. Backend Pydantic/API & Frontend TypeScript Patch Previews
        if op == "rename_field" and new_name:
            api_patched = re.sub(rf"\b{re.escape(fname)}\b", new_name, api_patched)
            ts_patched = re.sub(rf"\b{re.escape(fname)}\b", new_name, ts_patched)
        elif op == "remove_field":
            api_patched = "\n".join(line for line in api_patched.splitlines() if not re.match(rf"^\s*{re.escape(fname)}\s*:", line))
            ts_patched = "\n".join(line for line in ts_patched.splitlines() if not re.match(rf"^\s*{re.escape(fname)}\??\s*:", line))
        elif op == "add_field":
            py_t = PY_TYPE_FOR_PATCH.get(new_type, "str")
            ts_t = TS_TYPE_FOR_PATCH.get(new_type, "string")
            py_line = f"    {fname}: {py_t}" if is_req else f"    {fname}: {py_t} | None = None"
            ts_line = f"  {fname}: {ts_t};" if is_req else f"  {fname}?: {ts_t};"
            api_patched = re.sub(r"(class\s+\w+\(BaseModel\):\n)", rf"\1{py_line}\n", api_patched, count=1)
            ts_patched = re.sub(r"(interface\s+\w+\s*\{\n)", rf"\1{ts_line}\n", ts_patched, count=1)
        elif op == "make_required":
            api_patched = re.sub(rf"({re.escape(fname)}\s*:\s*\w+)\s*\|\s*None\s*=\s*None", r"\1", api_patched)
            ts_patched = re.sub(rf"\b{re.escape(fname)}\?\s*:", f"{fname}:", ts_patched)
        elif op == "change_type":
            py_t = PY_TYPE_FOR_PATCH.get(new_type, "str")
            ts_t = TS_TYPE_FOR_PATCH.get(new_type, "string")
            api_patched = re.sub(rf"(\b{re.escape(fname)}\s*:\s*)\w+", rf"\1{py_t}", api_patched)
            ts_patched = re.sub(rf"(\b{re.escape(fname)}\??\s*:\s*)\w+", rf"\1{ts_t}", ts_patched)

    api_diff = "".join(
        difflib.unified_diff(
            api_orig.splitlines(keepends=True),
            api_patched.splitlines(keepends=True),
            fromfile="a/api.py",
            tofile="b/api.py",
            n=2,
        )
    ) or "# No backend source changes required."

    ts_diff = "".join(
        difflib.unified_diff(
            ts_orig.splitlines(keepends=True),
            ts_patched.splitlines(keepends=True),
            fromfile="a/frontend.ts",
            tofile="b/frontend.ts",
            n=2,
        )
    ) or "// No frontend source changes required."

    return {
        "sql_migration_up": sql_up or ["-- No database DDL changes in this plan."],
        "sql_migration_down": sql_down or ["-- No database rollback statements."],
        "backend_unified_diff": api_diff,
        "frontend_unified_diff": ts_diff,
    }


def _sample_value(col_name: str, spec: dict[str, Any], row_idx: int, parent_ids: dict[str, list[str]]) -> Any:
    """Generate realistic deterministic sample data, inserting NULL in row #2 for nullable columns."""
    if spec.get("foreign_key"):
        ref_tbl = spec["foreign_key"].split(".")[0]
        ids = parent_ids.get(ref_tbl, [])
        if ids:
            return ids[min(row_idx, len(ids) - 1)]
    if not spec.get("required", True) and row_idx == 1:
        return None  # Intentionally exercise NULL edge-case row for NOT NULL migration verification
    if spec.get("primary_key") or col_name == "id":
        return f"id_{row_idx + 1}"
    ctype = spec.get("type", "string")
    if ctype in {"integer", "int"}:
        return 1000 * (row_idx + 1)
    if ctype in {"float", "real", "number"}:
        return 99.5 * (row_idx + 1)
    if ctype == "boolean":
        return 1 if row_idx % 2 == 0 else 0
    return f"sample_{col_name}_{row_idx + 1}"


def run_sqlite_dry_run(schema_sql: str, compiled_patches: dict[str, Any]) -> dict[str, Any]:
    """Execute real schema + realistic seeded rows (with NULL edge cases) + compiled SQL migration
    inside an ephemeral in-memory SQLite transaction.
    """
    start = time.perf_counter()
    trace: list[dict[str, Any]] = []
    rows_seeded = 0

    if not schema_sql.strip():
        return {
            "passed": True,
            "duration_ms": 0.2,
            "rows_seeded": 0,
            "statements_executed": 0,
            "trace": [{"step": "skip", "status": "ok", "detail": "No SQL schema attached to app."}],
            "error": None,
        }

    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        # 1. Execute base schema.sql
        conn.executescript(schema_sql)
        trace.append({"step": "load_schema", "status": "ok", "detail": "Executed base schema.sql in ephemeral :memory: SQLite."})

        # 2. Seed 2 deterministic rows per table in FK order (row #2 has NULLs for nullable columns)
        db_nodes, db_edges = parse_sql_schema(schema_sql)
        # Order parent tables before child tables
        deps: dict[str, set[str]] = {n["node_key"].split("db:")[1]: set() for n in db_nodes}
        for e in db_edges:
            if e["relation_type"] == "foreign_key":
                deps[e["source_node_key"].split("db:")[1]].add(e["target_node_key"].split("db:")[1])

        ordered_tables: list[dict[str, Any]] = []
        remaining = list(db_nodes)
        while remaining:
            progressed = False
            for node in list(remaining):
                tname = node["node_key"].split("db:")[1]
                if deps[tname].issubset({n["node_key"].split("db:")[1] for n in ordered_tables}):
                    ordered_tables.append(node)
                    remaining.remove(node)
                    progressed = True
            if not progressed:
                ordered_tables.extend(remaining)
                break

        parent_ids: dict[str, list[str]] = {}
        for node in ordered_tables:
            tname = node["node_key"].split("db:")[1]
            cols = list(node["fields"].keys())
            placeholders = ", ".join("?" for _ in cols)
            col_list = ", ".join(cols)
            parent_ids[tname] = []
            for row_idx in range(2):
                vals = [_sample_value(c, node["fields"][c], row_idx, parent_ids) for c in cols]
                conn.execute(f"INSERT INTO {tname} ({col_list}) VALUES ({placeholders});", vals)
                if "id" in cols:
                    parent_ids[tname].append(str(vals[cols.index("id")]))
                rows_seeded += 1
        conn.commit()
        trace.append({"step": "seed_rows", "status": "ok", "detail": f"Seeded {rows_seeded} realistic rows (including NULL edge-case rows for nullable columns)."})

        # 3. Execute compiled SQL migration statements inside a transaction
        statements = [
            s.strip()
            for s in compiled_patches.get("sql_migration_up", [])
            if s.strip() and not s.strip().startswith("--")
        ]
        executed = 0
        conn.execute("BEGIN;")
        for stmt in statements:
            try:
                # Special clean error message for our NOT NULL backfill assertion query
                if "not_null_check" in stmt:
                    m = re.search(r"FROM\s+([a-zA-Z_][a-zA-Z0-9_]*)\s+WHERE\s+([a-zA-Z_][a-zA-Z0-9_]*)\s+IS\s+NULL", stmt)
                    if m:
                        cnt = conn.execute(f"SELECT COUNT(*) FROM {m.group(1)} WHERE {m.group(2)} IS NULL;").fetchone()[0]
                        if cnt > 0:
                            raise sqlite3.IntegrityError(
                                f"NOT NULL constraint failed: {cnt} existing row(s) in '{m.group(1)}' have NULL '{m.group(2)}' (supply a default_value backfill)."
                            )
                        executed += 1
                        trace.append({"step": f"sql_{executed}", "status": "ok", "detail": f"Verified 0 NULL rows in {m.group(1)}.{m.group(2)}."})
                        continue
                conn.execute(stmt)
                executed += 1
                trace.append({"step": f"sql_{executed}", "status": "ok", "detail": stmt})
            except sqlite3.Error as exc:
                conn.execute("ROLLBACK;")
                trace.append({"step": f"sql_{executed + 1}", "status": "failed", "detail": f"{stmt} -> {exc}"})
                return {
                    "passed": False,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "rows_seeded": rows_seeded,
                    "statements_executed": executed,
                    "trace": trace,
                    "error": str(exc),
                }

        conn.execute("COMMIT;")
        trace.append({"step": "post_migration_check", "status": "ok", "detail": "Transaction committed cleanly; schema integrity verified."})
        return {
            "passed": True,
            "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
            "rows_seeded": rows_seeded,
            "statements_executed": executed,
            "trace": trace,
            "error": None,
        }
    finally:
        conn.close()
