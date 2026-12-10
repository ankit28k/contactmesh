"""Unit tests for the 3-Model ML Regression-Risk Engine and feedback retraining."""

import unittest

from backend.ml_risk_model import RegressionRiskEngine


class TestMLRiskEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = RegressionRiskEngine(seed=42)

    def test_both_ml_models_outperform_heuristic_baseline(self) -> None:
        ev = self.engine.evaluation_report
        heur = ev["models"]["heuristic_baseline"]["metrics"]
        lr = ev["models"]["logistic_regression"]["metrics"]
        gbdt = ev["models"]["gbdt_ensemble"]["metrics"]

        self.assertGreater(lr["roc_auc"], 0.80)
        self.assertGreater(gbdt["roc_auc"], 0.80)
        self.assertGreater(lr["roc_auc"], heur["roc_auc"])
        self.assertGreater(gbdt["roc_auc"], heur["roc_auc"])
        self.assertLess(lr["brier_score"], heur["brier_score"])
        self.assertLess(gbdt["brier_score"], heur["brier_score"])

    def test_risk_monotonicity_safe_vs_critical(self) -> None:
        safe = self.engine.predict(
            {
                "blast_radius_count": 1, "breaking_changes": 0, "warning_changes": 0,
                "cross_layer_hops": 0, "touches_database": 0, "touches_api": 0, "touches_frontend": 1,
                "field_removals_or_renames": 0, "type_changes": 0, "nullable_to_required": 0,
                "type_narrowing_count": 0, "fk_fan_in": 0, "avg_node_failure_rate": 0.03, "max_fan_in": 0,
            }
        )
        risky = self.engine.predict(
            {
                "blast_radius_count": 8, "breaking_changes": 4, "warning_changes": 1,
                "cross_layer_hops": 2, "touches_database": 1, "touches_api": 1, "touches_frontend": 1,
                "field_removals_or_renames": 2, "type_changes": 1, "nullable_to_required": 1,
                "type_narrowing_count": 1, "fk_fan_in": 2, "avg_node_failure_rate": 0.25, "max_fan_in": 4,
            }
        )
        self.assertLess(safe["regression_probability"], 0.30)
        self.assertGreater(risky["regression_probability"], 0.80)
        self.assertEqual(safe["recommended_verification_tier"], "fast_lint")
        self.assertEqual(risky["recommended_verification_tier"], "full_e2e_sandbox")

    def test_feedback_retraining_incorporates_new_rows(self) -> None:
        fb = [
            ({"blast_radius_count": 6, "breaking_changes": 2, "touches_database": 1, "nullable_to_required": 1}, 1),
            ({"blast_radius_count": 1, "breaking_changes": 0, "touches_frontend": 1}, 0),
        ]
        report = self.engine.train_and_evaluate(feedback_rows=fb)
        self.assertEqual(report["feedback_rows_incorporated"], 2)
        self.assertEqual(report["dataset_size"], 602)


if __name__ == "__main__":
    unittest.main()
