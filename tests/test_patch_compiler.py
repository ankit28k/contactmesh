"""Unit tests for deterministic Patch Compiler (SQL/Py/TS diffs) and live :memory: SQLite dry-run."""

from pathlib import Path
import unittest

from backend.code_parser import parse_code_bundle
from backend.patch_compiler import compile_patches, run_sqlite_dry_run

DEMO_DIR = Path(__file__).resolve().parent.parent / "demo_repos" / "invoiceflow"


class TestPatchCompilerAndDryRun(unittest.TestCase):
    def setUp(self) -> None:
        self.schema_sql = (DEMO_DIR / "schema.sql").read_text(encoding="utf-8")
        self.api_py = (DEMO_DIR / "api.py").read_text(encoding="utf-8")
        self.frontend_ts = (DEMO_DIR / "frontend.ts").read_text(encoding="utf-8")
        self.bundle = {"schema_sql": self.schema_sql, "api_py": self.api_py, "frontend_ts": self.frontend_ts}
        self.nodes = parse_code_bundle(self.schema_sql, self.api_py, self.frontend_ts)["nodes"]

    def test_generates_sql_python_ts_diffs_and_passes_safe_dry_run(self) -> None:
        changes = [{"target_node_key": "db:invoices", "operation": "rename_field", "field_name": "amount_cents", "new_field_name": "total_minor_units"}]
        patches = compile_patches(changes, self.bundle, self.nodes)

        self.assertTrue(any("RENAME COLUMN amount_cents TO total_minor_units" in s for s in patches["sql_migration_up"]))
        self.assertIn("-    amount_cents: int", patches["backend_unified_diff"])
        self.assertIn("+    total_minor_units: int", patches["backend_unified_diff"])
        self.assertIn("+  total_minor_units: number;", patches["frontend_unified_diff"])

        dry_run = run_sqlite_dry_run(self.schema_sql, patches)
        self.assertTrue(dry_run["passed"], f"Expected dry-run pass, got error: {dry_run['error']}")
        self.assertGreaterEqual(dry_run["rows_seeded"], 4)

    def test_unsafe_not_null_without_backfill_fails_sqlite_dry_run_deterministically(self) -> None:
        # tax_id is nullable; seeded row #2 has NULL tax_id -> must fail without default_value
        unsafe_changes = [{"target_node_key": "db:invoices", "operation": "make_required", "field_name": "tax_id"}]
        patches = compile_patches(unsafe_changes, self.bundle, self.nodes)
        dry_run = run_sqlite_dry_run(self.schema_sql, patches)
        self.assertFalse(dry_run["passed"])
        self.assertIn("NOT NULL constraint failed", dry_run["error"])

    def test_not_null_with_backfill_default_passes_sqlite_dry_run(self) -> None:
        safe_changes = [{"target_node_key": "db:invoices", "operation": "make_required", "field_name": "tax_id", "default_value": "PENDING"}]
        patches = compile_patches(safe_changes, self.bundle, self.nodes)
        dry_run = run_sqlite_dry_run(self.schema_sql, patches)
        self.assertTrue(dry_run["passed"], f"Expected backfill dry-run pass, got error: {dry_run['error']}")


if __name__ == "__main__":
    unittest.main()
