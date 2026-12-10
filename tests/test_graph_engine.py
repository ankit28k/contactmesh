"""Unit tests for the deterministic Cross-Layer Contract Graph Engine."""

import unittest

from backend.graph_engine import ContractGraphEngine, apply_changes_to_node_fields


class TestContractGraphEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.nodes = [
            {
                "node_key": "db:orders",
                "layer": "database",
                "node_type": "table",
                "owner_agent": "database_agent",
                "historical_failure_rate": 0.12,
                "fields": {
                    "id": {"type": "string", "required": True, "nullable": False},
                    "total_cents": {"type": "integer", "required": True, "nullable": False},
                    "coupon": {"type": "string", "required": False, "nullable": True},
                },
            },
            {
                "node_key": "api:GET /orders",
                "layer": "api",
                "node_type": "endpoint",
                "owner_agent": "backend_agent",
                "historical_failure_rate": 0.08,
                "fields": {
                    "id": {"type": "string", "required": True, "nullable": False},
                    "total_cents": {"type": "integer", "required": True, "nullable": False},
                },
            },
            {
                "node_key": "ui:OrderList",
                "layer": "frontend",
                "node_type": "component",
                "owner_agent": "frontend_agent",
                "historical_failure_rate": 0.05,
                "fields": {
                    "id": {"type": "string", "required": True, "nullable": False},
                    "total_cents": {"type": "integer", "required": True, "nullable": False},
                },
            },
        ]
        self.edges = [
            {"source_node_key": "api:GET /orders", "target_node_key": "db:orders", "relation_type": "reads_table", "contract_fields": ["id", "total_cents"]},
            {"source_node_key": "ui:OrderList", "target_node_key": "api:GET /orders", "relation_type": "calls_endpoint", "contract_fields": ["id", "total_cents"]},
        ]

    def test_acyclic_and_cycle_detection(self) -> None:
        self.assertEqual(ContractGraphEngine(self.nodes, self.edges).detect_cycles(), [])
        cyclic = self.edges + [{"source_node_key": "db:orders", "target_node_key": "ui:OrderList", "relation_type": "depends_on", "contract_fields": []}]
        cycles = ContractGraphEngine(self.nodes, cyclic).detect_cycles()
        self.assertGreaterEqual(len(cycles), 1)
        self.assertEqual(cycles[0][0], cycles[0][-1])

    def test_blast_radius_and_kahn_topological_order(self) -> None:
        result = ContractGraphEngine(self.nodes, self.edges).analyze_changes(
            [{"target_node_key": "db:orders", "operation": "rename_field", "field_name": "total_cents", "new_field_name": "amount_minor"}]
        )
        self.assertEqual(result["summary"]["breaking_changes"], 1)
        self.assertEqual(result["blast_radius"]["blast_radius_count"], 3)
        self.assertEqual(result["topological_patch_order"], ["db:orders", "api:GET /orders", "ui:OrderList"])
        self.assertEqual(len(result["ml_features"]), 14)

    def test_safe_type_widening_vs_breaking_narrowing(self) -> None:
        engine = ContractGraphEngine(self.nodes, self.edges)
        widen = engine.analyze_changes([{"target_node_key": "db:orders", "operation": "change_type", "field_name": "total_cents", "new_type": "real"}])
        self.assertEqual(widen["summary"]["breaking_changes"], 0)
        self.assertEqual(widen["summary"]["warning_changes"], 1)

        narrow = engine.analyze_changes([{"target_node_key": "db:orders", "operation": "change_type", "field_name": "total_cents", "new_type": "boolean"}])
        self.assertEqual(narrow["summary"]["breaking_changes"], 1)
        self.assertEqual(narrow["ml_features"]["type_narrowing_count"], 1)

    def test_apply_changes_to_node_fields(self) -> None:
        updated = apply_changes_to_node_fields(
            self.nodes[0]["fields"],
            [
                {"operation": "add_field", "field_name": "notes", "new_type": "string", "required": False},
                {"operation": "make_required", "field_name": "coupon", "default_value": "NONE"},
            ],
        )
        self.assertIn("notes", updated)
        self.assertTrue(updated["coupon"]["required"])


if __name__ == "__main__":
    unittest.main()
