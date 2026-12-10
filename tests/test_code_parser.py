"""Unit tests for the real multi-layer static code parser (SQL + FastAPI AST + TypeScript)."""

from pathlib import Path
import unittest

from backend.code_parser import CodeParseError, parse_code_bundle

DEMO_DIR = Path(__file__).resolve().parent.parent / "demo_repos" / "invoiceflow"


class TestCodeParser(unittest.TestCase):
    def test_parses_invoiceflow_demo_repo_across_all_three_layers(self) -> None:
        parsed = parse_code_bundle(
            (DEMO_DIR / "schema.sql").read_text(encoding="utf-8"),
            (DEMO_DIR / "api.py").read_text(encoding="utf-8"),
            (DEMO_DIR / "frontend.ts").read_text(encoding="utf-8"),
        )
        summary = parsed["parse_summary"]
        self.assertEqual(summary["tables_parsed"], 2)
        self.assertEqual(summary["endpoints_parsed"], 3)
        self.assertEqual(summary["components_parsed"], 3)
        self.assertGreaterEqual(summary["edges_extracted"], 7)

        node_keys = {n["node_key"] for n in parsed["nodes"]}
        self.assertIn("db:invoices", node_keys)
        self.assertIn("api:GET /api/invoices", node_keys)
        self.assertIn("ui:InvoiceTable", node_keys)

        # Verify FK edge extracted from SQL DDL
        fk_edges = [e for e in parsed["edges"] if e["relation_type"] == "foreign_key"]
        self.assertEqual(len(fk_edges), 1)
        self.assertEqual(fk_edges[0]["source_node_key"], "db:invoices")
        self.assertEqual(fk_edges[0]["target_node_key"], "db:users")

    def test_invalid_python_syntax_raises_code_parse_error(self) -> None:
        with self.assertRaises(CodeParseError):
            parse_code_bundle(
                "CREATE TABLE t (id TEXT PRIMARY KEY);",
                "def broken(:\n    pass",
                "export function Comp() { return fetch('/api/t'); }",
            )

    def test_missing_create_table_raises_code_parse_error(self) -> None:
        with self.assertRaises(CodeParseError):
            parse_code_bundle(
                "-- no tables here",
                "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/api/x')\ndef x(): return 1",
                "export function Comp() { return fetch('/api/x'); }",
            )


if __name__ == "__main__":
    unittest.main()
