"""End-to-end API integration tests for ContractMesh."""

from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


class TestContractMeshAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_file = str(Path(self.tmp_dir.name) / "test_mesh.db")
        self.app = create_app(settings=Settings(db_path=db_file, log_level="WARNING"), seed=True)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_health_and_seeded_repos(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

        apps = self.client.get("/api/apps").json()["apps"]
        self.assertEqual(len(apps), 2)

        graph = self.client.get("/api/apps/app_invoiceflow").json()
        self.assertTrue(graph["graph_health"]["is_dag"])
        self.assertGreaterEqual(len(graph["nodes"]), 8)

    def test_live_code_ingest_endpoint(self) -> None:
        res = self.client.post(
            "/api/apps/ingest",
            json={
                "name": "IngestTestApp",
                "description": "Integration test for live parser",
                "schema_sql": "CREATE TABLE items (id TEXT PRIMARY KEY NOT NULL, sku TEXT NOT NULL);",
                "api_py": (
                    "from fastapi import FastAPI\nfrom pydantic import BaseModel\napp = FastAPI()\n"
                    "class Item(BaseModel):\n    id: str\n    sku: str\n"
                    "@app.get('/api/items', response_model=Item)\n"
                    "def list_items():\n    return 'SELECT id, sku FROM items'\n"
                ),
                "frontend_ts": (
                    "export interface ItemRow { id: string; sku: string; }\n"
                    "export async function ItemList() { const r = await fetch('/api/items'); const d: ItemRow[] = await r.json(); return d; }"
                ),
            },
        )
        self.assertEqual(res.status_code, 201)
        body = res.json()
        self.assertEqual(body["parse_summary"]["tables_parsed"], 1)
        self.assertEqual(body["parse_summary"]["endpoints_parsed"], 1)
        self.assertEqual(body["parse_summary"]["components_parsed"], 1)

    def test_full_lifecycle_idempotency_dry_run_verify_and_rollback(self) -> None:
        payload = {
            "app_id": "app_invoiceflow",
            "title": "Add optional referral_code to invoices",
            "prompt_intent": "Support referral tracking on invoices.",
            "proposing_agent": "database_agent",
            "base_snapshot_version": 1,
            "proposed_changes": [
                {"target_node_key": "db:invoices", "operation": "add_field", "field_name": "referral_code", "new_type": "string", "required": False}
            ],
        }
        r1 = self.client.post("/api/plans", json=payload, headers={"Idempotency-Key": "mesh_idem_1"})
        self.assertEqual(r1.status_code, 201)
        plan_id = r1.json()["plan"]["id"]

        # Idempotent replay
        r2 = self.client.post("/api/plans", json=payload, headers={"Idempotency-Key": "mesh_idem_1"})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(r2.json()["plan"]["id"], plan_id)

        # Live SQLite dry-run
        dr = self.client.post(f"/api/plans/{plan_id}/dry-run")
        self.assertEqual(dr.status_code, 200)
        self.assertTrue(dr.json()["dry_run_result"]["passed"])

        # Approve -> Execute -> Verify -> Rollback
        self.assertEqual(self.client.post(f"/api/plans/{plan_id}/transition", json={"target_status": "APPROVED", "actor": "tester"}).status_code, 200)
        self.assertEqual(self.client.post(f"/api/plans/{plan_id}/transition", json={"target_status": "EXECUTING", "actor": "tester", "expected_snapshot_version": 1}).status_code, 200)
        self.assertEqual(self.client.post(f"/api/plans/{plan_id}/transition", json={"target_status": "VERIFIED", "actor": "tester"}).status_code, 200)

        graph_after = self.client.get("/api/apps/app_invoiceflow").json()
        self.assertEqual(graph_after["app"]["snapshot_version"], 2)
        inv = next(n for n in graph_after["nodes"] if n["node_key"] == "db:invoices")
        self.assertIn("referral_code", inv["fields"])

        self.assertEqual(self.client.post(f"/api/plans/{plan_id}/transition", json={"target_status": "ROLLED_BACK", "actor": "tester"}).status_code, 200)
        graph_rb = self.client.get("/api/apps/app_invoiceflow").json()
        inv_rb = next(n for n in graph_rb["nodes"] if n["node_key"] == "db:invoices")
        self.assertNotIn("referral_code", inv_rb["fields"])

        # Retrain ML incorporating logged dry-run + verified + rollback feedback events
        rt = self.client.post("/api/ml/retrain")
        self.assertEqual(rt.status_code, 200)
        self.assertGreaterEqual(rt.json()["evaluation"]["feedback_rows_incorporated"], 3)

    def test_stale_snapshot_409_and_pydantic_422(self) -> None:
        stale = self.client.post(
            "/api/plans",
            json={
                "app_id": "app_invoiceflow",
                "title": "Stale plan",
                "prompt_intent": "Testing stale version rejection.",
                "proposing_agent": "backend_agent",
                "base_snapshot_version": 99,
                "proposed_changes": [{"target_node_key": "db:invoices", "operation": "add_field", "field_name": "x", "new_type": "string"}],
            },
        )
        self.assertEqual(stale.status_code, 409)

        bad = self.client.post(
            "/api/plans",
            json={
                "app_id": "app_invoiceflow",
                "title": "Missing new_field_name",
                "prompt_intent": "Testing Pydantic cross-field validator.",
                "proposing_agent": "backend_agent",
                "base_snapshot_version": 1,
                "proposed_changes": [{"target_node_key": "db:invoices", "operation": "rename_field", "field_name": "currency"}],
            },
        )
        self.assertEqual(bad.status_code, 422)


if __name__ == "__main__":
    unittest.main()
