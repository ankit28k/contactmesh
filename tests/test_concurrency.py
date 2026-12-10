"""True multi-threaded concurrency race test verifying optimistic locking under SQLite WAL + BEGIN IMMEDIATE."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


class TestMultiThreadedOptimisticConcurrency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_file = str(Path(self.tmp_dir.name) / "race_test.db")
        self.app = create_app(settings=Settings(db_path=db_file, log_level="WARNING"), seed=True)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_concurrent_plan_executions_allow_strictly_one_winner(self) -> None:
        """Spawn N=6 concurrent threads executing separate APPROVED plans against snapshot v1.
        Assert strictly 1 succeeds (HTTP 200) and N-1 fail with HTTP 409 Conflict.
        """
        n_threads = 6
        plan_ids: list[str] = []

        # Create and approve 6 distinct plans all targeting snapshot v1
        for i in range(n_threads):
            r = self.client.post(
                "/api/plans",
                json={
                    "app_id": "app_invoiceflow",
                    "title": f"Concurrent Agent Edit #{i}",
                    "prompt_intent": f"Parallel agent #{i} proposing an additive column on v1.",
                    "proposing_agent": "database_agent",
                    "base_snapshot_version": 1,
                    "proposed_changes": [
                        {
                            "target_node_key": "db:invoices",
                            "operation": "add_field",
                            "field_name": f"concurrent_col_{i}",
                            "new_type": "string",
                            "required": False,
                        }
                    ],
                },
            )
            self.assertEqual(r.status_code, 201)
            pid = r.json()["plan"]["id"]
            ap = self.client.post(f"/api/plans/{pid}/transition", json={"target_status": "APPROVED", "actor": f"agent_{i}"})
            self.assertEqual(ap.status_code, 200)
            plan_ids.append(pid)

        barrier = threading.Barrier(n_threads)

        def execute_plan(pid: str) -> int:
            barrier.wait()
            resp = self.client.post(
                f"/api/plans/{pid}/transition",
                json={"target_status": "EXECUTING", "actor": "race_worker", "expected_snapshot_version": 1},
            )
            return resp.status_code

        with ThreadPoolExecutor(max_workers=n_threads) as pool:
            statuses = list(pool.map(execute_plan, plan_ids))

        successes = statuses.count(200)
        conflicts = statuses.count(409)
        self.assertEqual(successes, 1, f"Expected strictly 1 winner, got statuses={statuses}")
        self.assertEqual(conflicts, n_threads - 1, f"Expected {n_threads - 1} HTTP 409 conflicts, got statuses={statuses}")

        # Verify app snapshot advanced strictly once (v1 -> v2)
        app_after = self.client.get("/api/apps/app_invoiceflow").json()["app"]
        self.assertEqual(app_after["snapshot_version"], 2)


if __name__ == "__main__":
    unittest.main()
