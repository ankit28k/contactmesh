"""Multi-Model ML Regression-Risk Engine with 5-Fold Stratified CV & Online Feedback Retraining.

Benchmarks 3 approaches on 14 structural graph & code-coupling features:
1. Static Rule Heuristic Baseline (`breaking_changes >= 1`)
2. L2-Regularized Logistic Regression (NumPy + SciPy L-BFGS-B)
3. Gradient Boosted Decision Trees (pure NumPy depth-2 regression trees on log-loss)
"""

from dataclasses import dataclass
import time
from typing import Any
import numpy as np
from scipy.optimize import minimize

FEATURE_NAMES = [
    "blast_radius_count",
    "breaking_changes",
    "warning_changes",
    "cross_layer_hops",
    "touches_database",
    "touches_api",
    "touches_frontend",
    "field_removals_or_renames",
    "type_changes",
    "nullable_to_required",
    "type_narrowing_count",
    "fk_fan_in",
    "avg_node_failure_rate",
    "max_fan_in",
]

FEATURE_LABELS = {
    "blast_radius_count": "Blast Radius (Nodes Impacted)",
    "breaking_changes": "Breaking Contract Violations",
    "warning_changes": "Contract Warnings",
    "cross_layer_hops": "Cross-Layer Span (DB->API->UI)",
    "touches_database": "Touches Database Layer",
    "touches_api": "Touches API Layer",
    "touches_frontend": "Touches Frontend Layer",
    "field_removals_or_renames": "Field Removals / Renames",
    "type_changes": "Field Type Mutations",
    "nullable_to_required": "Nullable -> NOT NULL Tightening",
    "type_narrowing_count": "Breaking Type Narrowing",
    "fk_fan_in": "Foreign-Key Fan-In",
    "avg_node_failure_rate": "Historical Node Failure Rate",
    "max_fan_in": "Max Consumer Fan-In",
}


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -35.0, 35.0)))


def compute_roc_auc(y_true: np.ndarray, y_scores: np.ndarray) -> float:
    y_true = np.asarray(y_true, dtype=int)
    y_scores = np.asarray(y_scores, dtype=float)
    pos = y_scores[y_true == 1]
    neg = y_scores[y_true == 0]
    if len(pos) == 0 or len(neg) == 0:
        return 0.5
    diffs = pos[:, None] - neg[None, :]
    return float((np.sum(diffs > 0) + 0.5 * np.sum(diffs == 0)) / (len(pos) * len(neg)))


def compute_metrics(y_true: np.ndarray, y_prob: np.ndarray, latency_ms: float, threshold: float = 0.5) -> dict[str, float]:
    y_pred = (y_prob >= threshold).astype(int)
    tp = int(np.sum((y_true == 1) & (y_pred == 1)))
    tn = int(np.sum((y_true == 0) & (y_pred == 0)))
    fp = int(np.sum((y_true == 0) & (y_pred == 1)))
    fn = int(np.sum((y_true == 1) & (y_pred == 0)))
    accuracy = (tp + tn) / max(1, len(y_true))
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = 2 * precision * recall / max(1e-9, precision + recall)
    brier = float(np.mean((y_prob - y_true) ** 2))
    auc = compute_roc_auc(y_true, y_prob)
    return {
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "roc_auc": round(auc, 4),
        "brier_score": round(brier, 4),
        "inference_latency_ms": round(latency_ms, 4),
    }


def generate_benchmark_dataset(n_samples: int = 600, seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    """Generate a reproducible 600-sample benchmark of multi-agent full-stack schema changes."""
    rng = np.random.default_rng(seed)
    X = np.zeros((n_samples, len(FEATURE_NAMES)), dtype=float)
    y = np.zeros(n_samples, dtype=int)

    for i in range(n_samples):
        touches_db = int(rng.random() < 0.45)
        touches_api = int(rng.random() < 0.72) if not touches_db else 1
        touches_ui = int(rng.random() < 0.62)
        cross_layer_hops = max(0, (touches_db + touches_api + touches_ui) - 1)
        max_fan_in = int(rng.integers(0, 7)) if (touches_db or touches_api) else int(rng.integers(0, 2))
        fk_fan_in = int(rng.integers(0, 4)) if touches_db else 0
        blast_radius = max(1, min(14, 1 + cross_layer_hops * int(rng.integers(1, 3)) + max_fan_in))

        rem_ren = int(rng.binomial(3, 0.22))
        type_ch = int(rng.binomial(2, 0.20))
        nullable_to_req = int(rng.random() < (0.30 if touches_db else 0.10))
        type_narrow = int(type_ch > 0 and rng.random() < 0.65)
        breaking = int(min(10, rem_ren * max(1, max_fan_in // 2) + type_narrow + nullable_to_req))
        warnings = int(rng.integers(0, 4))
        avg_fail = float(np.clip(rng.beta(1.5, 8.5), 0.01, 0.65))

        row = np.array(
            [
                blast_radius,
                breaking,
                warnings,
                cross_layer_hops,
                touches_db,
                touches_api,
                touches_ui,
                rem_ren,
                type_ch,
                nullable_to_req,
                type_narrow,
                fk_fan_in,
                avg_fail,
                max_fan_in,
            ],
            dtype=float,
        )
        X[i] = row

        # Realistic non-linear interaction structure (e.g., DB + NOT NULL + fan-in spikes failure)
        logit = (
            -4.10
            + 0.22 * blast_radius
            + 0.72 * breaking
            + 0.14 * warnings
            + 0.48 * cross_layer_hops
            + 0.55 * touches_db
            + 0.18 * touches_api
            + 0.12 * touches_ui
            + 0.55 * rem_ren
            + 0.35 * type_ch
            + 1.05 * nullable_to_req
            + 0.85 * type_narrow
            + 0.32 * fk_fan_in
            + 4.60 * avg_fail
            + 0.20 * max_fan_in
            + (1.25 if (touches_db and nullable_to_req and max_fan_in >= 2) else 0.0)
            + (0.95 if (fk_fan_in >= 2 and rem_ren >= 1) else 0.0)
            + float(rng.normal(0.0, 0.55))
        )
        prob = float(_sigmoid(np.array([logit]))[0])
        y[i] = int(rng.random() < prob)

    return X, y


class HeuristicBaseline:
    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        breaking = X[:, FEATURE_NAMES.index("breaking_changes")]
        return np.where(breaking >= 1, 0.78, 0.16)


class L2LogisticModel:
    def __init__(self, l2_lambda: float = 0.6) -> None:
        self.l2_lambda = l2_lambda
        self.mean_ = np.zeros(len(FEATURE_NAMES))
        self.std_ = np.ones(len(FEATURE_NAMES))
        self.weights_ = np.zeros(len(FEATURE_NAMES))
        self.bias_ = 0.0

    def fit(self, X: np.ndarray, y: np.ndarray) -> "L2LogisticModel":
        self.mean_ = X.mean(axis=0)
        std = X.std(axis=0)
        self.std_ = np.where(std < 1e-8, 1.0, std)
        Z = (X - self.mean_) / self.std_
        n = len(y)

        def loss_and_grad(params: np.ndarray) -> tuple[float, np.ndarray]:
            w, b = params[:-1], params[-1]
            preds = _sigmoid(Z @ w + b)
            eps = 1e-12
            loss = -np.mean(y * np.log(preds + eps) + (1 - y) * np.log(1 - preds + eps))
            loss += 0.5 * (self.l2_lambda / n) * float(np.sum(w * w))
            err = (preds - y) / n
            return float(loss), np.append(Z.T @ err + (self.l2_lambda / n) * w, float(np.sum(err)))

        res = minimize(loss_and_grad, x0=np.zeros(Z.shape[1] + 1), jac=True, method="L-BFGS-B")
        self.weights_ = res.x[:-1]
        self.bias_ = float(res.x[-1])
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        Z = (X - self.mean_) / self.std_
        return _sigmoid(Z @ self.weights_ + self.bias_)


@dataclass
class _TreeNode:
    feature_idx: int = -1
    threshold: float = 0.0
    value: float = 0.0
    left: "_TreeNode | None" = None
    right: "_TreeNode | None" = None


class NumpyGBDTModel:
    """Lightweight pure-NumPy Gradient Boosted Decision Tree classifier (binary log-loss)."""

    def __init__(self, n_estimators: int = 45, learning_rate: float = 0.10, max_depth: int = 2, min_samples_leaf: int = 8) -> None:
        self.n_estimators = n_estimators
        self.learning_rate = learning_rate
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.init_logit_ = 0.0
        self.trees_: list[_TreeNode] = []
        self.feature_importances_ = np.zeros(len(FEATURE_NAMES))

    def _build_tree(self, X: np.ndarray, grad: np.ndarray, hess: np.ndarray, depth: int) -> _TreeNode:
        # Newton step leaf value with L2 leaf regularization (lambda = 2.0)
        leaf_val = float(-np.sum(grad) / (np.sum(hess) + 2.0))
        if depth >= self.max_depth or len(grad) < 2 * self.min_samples_leaf:
            return _TreeNode(value=leaf_val)

        best_gain = 0.0
        best_feat = -1
        best_thresh = 0.0
        total_g = float(np.sum(grad))
        total_h = float(np.sum(hess))
        parent_score = (total_g * total_g) / (total_h + 2.0)

        for f_idx in range(X.shape[1]):
            col = X[:, f_idx]
            uniq = np.unique(col)
            if len(uniq) <= 1:
                continue
            # Evaluate up to 8 quantile thresholds per feature for speed & regularization
            thresholds = uniq[:-1] if len(uniq) <= 8 else np.quantile(uniq, np.linspace(0.15, 0.85, 7))
            for thr in thresholds:
                left_mask = col <= thr
                n_left = int(np.sum(left_mask))
                if n_left < self.min_samples_leaf or (len(col) - n_left) < self.min_samples_leaf:
                    continue
                g_l = float(np.sum(grad[left_mask]))
                h_l = float(np.sum(hess[left_mask]))
                g_r = total_g - g_l
                h_r = total_h - h_l
                gain = (g_l * g_l) / (h_l + 2.0) + (g_r * g_r) / (h_r + 2.0) - parent_score
                if gain > best_gain:
                    best_gain = gain
                    best_feat = f_idx
                    best_thresh = float(thr)

        if best_feat == -1 or best_gain <= 1e-4:
            return _TreeNode(value=leaf_val)

        self.feature_importances_[best_feat] += best_gain
        left_mask = X[:, best_feat] <= best_thresh
        return _TreeNode(
            feature_idx=best_feat,
            threshold=best_thresh,
            value=leaf_val,
            left=self._build_tree(X[left_mask], grad[left_mask], hess[left_mask], depth + 1),
            right=self._build_tree(X[~left_mask], grad[~left_mask], hess[~left_mask], depth + 1),
        )

    def _predict_tree_row(self, node: _TreeNode, row: np.ndarray) -> float:
        while node.left is not None and node.right is not None:
            node = node.left if row[node.feature_idx] <= node.threshold else node.right
        return node.value

    def fit(self, X: np.ndarray, y: np.ndarray) -> "NumpyGBDTModel":
        p0 = float(np.clip(np.mean(y), 1e-4, 1.0 - 1e-4))
        self.init_logit_ = float(np.log(p0 / (1.0 - p0)))
        logits = np.full(len(y), self.init_logit_, dtype=float)
        self.trees_ = []
        self.feature_importances_ = np.zeros(X.shape[1], dtype=float)

        for _ in range(self.n_estimators):
            probs = _sigmoid(logits)
            grad = probs - y
            hess = np.maximum(probs * (1.0 - probs), 1e-4)
            tree = self._build_tree(X, grad, hess, depth=0)
            self.trees_.append(tree)
            preds = np.array([self._predict_tree_row(tree, row) for row in X], dtype=float)
            logits += self.learning_rate * preds

        total_imp = float(np.sum(self.feature_importances_))
        if total_imp > 0:
            self.feature_importances_ /= total_imp
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        logits = np.full(len(X), self.init_logit_, dtype=float)
        for tree in self.trees_:
            logits += self.learning_rate * np.array([self._predict_tree_row(tree, row) for row in X], dtype=float)
        return _sigmoid(logits)


class RegressionRiskEngine:
    """Multi-model evaluator and production scorer with online feedback retraining."""

    def __init__(self, seed: int = 42) -> None:
        self.seed = seed
        self.logistic_model = L2LogisticModel()
        self.gbdt_model = NumpyGBDTModel()
        self.selected_model_name = "logistic_regression"
        self.feedback_rows_used = 0
        self.evaluation_report: dict[str, Any] = {}
        self.train_and_evaluate()

    def train_and_evaluate(self, feedback_rows: list[tuple[dict[str, Any], int]] | None = None) -> dict[str, Any]:
        X_base, y_base = generate_benchmark_dataset(n_samples=600, seed=self.seed)
        if feedback_rows:
            X_fb = np.array([[float(f.get(name, 0.0)) for name in FEATURE_NAMES] for f, _ in feedback_rows], dtype=float)
            y_fb = np.array([int(lbl) for _, lbl in feedback_rows], dtype=int)
            X = np.vstack([X_base, X_fb])
            y = np.concatenate([y_base, y_fb])
            self.feedback_rows_used = len(feedback_rows)
        else:
            X, y = X_base, y_base
            self.feedback_rows_used = 0

        pos_idx = np.where(y == 1)[0]
        neg_idx = np.where(y == 0)[0]
        folds = 5

        oof_heur = np.zeros(len(y), dtype=float)
        oof_lr = np.zeros(len(y), dtype=float)
        oof_gbdt = np.zeros(len(y), dtype=float)
        t_heur = t_lr = t_gbdt = 0.0
        heur = HeuristicBaseline()

        for fold in range(folds):
            val_idx = np.concatenate([pos_idx[fold::folds], neg_idx[fold::folds]])
            train_mask = np.ones(len(y), dtype=bool)
            train_mask[val_idx] = False
            X_tr, y_tr, X_va = X[train_mask], y[train_mask], X[val_idx]

            t0 = time.perf_counter()
            oof_heur[val_idx] = heur.predict_proba(X_va)
            t_heur += (time.perf_counter() - t0) * 1000.0

            lr = L2LogisticModel().fit(X_tr, y_tr)
            t0 = time.perf_counter()
            oof_lr[val_idx] = lr.predict_proba(X_va)
            t_lr += (time.perf_counter() - t0) * 1000.0

            gb = NumpyGBDTModel().fit(X_tr, y_tr)
            t0 = time.perf_counter()
            oof_gbdt[val_idx] = gb.predict_proba(X_va)
            t_gbdt += (time.perf_counter() - t0) * 1000.0

        # Fit final production models on full dataset
        self.logistic_model = L2LogisticModel().fit(X, y)
        self.gbdt_model = NumpyGBDTModel().fit(X, y)

        m_heur = compute_metrics(y, oof_heur, t_heur / len(y))
        m_lr = compute_metrics(y, oof_lr, t_lr / len(y))
        m_gbdt = compute_metrics(y, oof_gbdt, t_gbdt / len(y))

        # Select production model by highest ROC-AUC (with Brier tie-breaker)
        if (m_gbdt["roc_auc"], -m_gbdt["brier_score"]) > (m_lr["roc_auc"], -m_lr["brier_score"]):
            self.selected_model_name = "gbdt_ensemble"
            prod_metrics = m_gbdt
        else:
            self.selected_model_name = "logistic_regression"
            prod_metrics = m_lr

        feature_weights = [
            {
                "feature": name,
                "label": FEATURE_LABELS[name],
                "standardized_weight": round(float(self.logistic_model.weights_[idx]), 4),
                "gbdt_importance": round(float(self.gbdt_model.feature_importances_[idx]), 4),
            }
            for idx, name in enumerate(FEATURE_NAMES)
        ]
        feature_weights.sort(key=lambda item: abs(item["standardized_weight"]), reverse=True)

        self.evaluation_report = {
            "selected_production_model": self.selected_model_name,
            "dataset_size": int(len(y)),
            "feedback_rows_incorporated": self.feedback_rows_used,
            "positive_rate": round(float(np.mean(y)), 4),
            "cv_folds": folds,
            "models": {
                "heuristic_baseline": {
                    "label": "Static Rule Baseline (breaking_changes >= 1)",
                    "metrics": m_heur,
                },
                "logistic_regression": {
                    "label": "L2-Regularized Logistic Regression (SciPy L-BFGS-B)",
                    "metrics": m_lr,
                },
                "gbdt_ensemble": {
                    "label": "Gradient Boosted Decision Trees (NumPy Log-Loss GBDT)",
                    "metrics": m_gbdt,
                },
            },
            "production_metrics": prod_metrics,
            "auc_lift_over_baseline": round(prod_metrics["roc_auc"] - m_heur["roc_auc"], 4),
            "brier_improvement_over_baseline": round(m_heur["brier_score"] - prod_metrics["brier_score"], 4),
            "feature_importance": feature_weights,
        }
        return self.evaluation_report

    def predict(self, features: dict[str, Any]) -> dict[str, Any]:
        x = np.array([[float(features.get(name, 0.0)) for name in FEATURE_NAMES]], dtype=float)
        if self.selected_model_name == "gbdt_ensemble":
            prob = float(self.gbdt_model.predict_proba(x)[0])
        else:
            prob = float(self.logistic_model.predict_proba(x)[0])

        lr_prob = float(self.logistic_model.predict_proba(x)[0])
        gbdt_prob = float(self.gbdt_model.predict_proba(x)[0])

        if prob < 0.25:
            risk_tier = "LOW"
            verification_tier = "fast_lint"
            estimated_credits_saved = 8
        elif prob < 0.55:
            risk_tier = "MEDIUM"
            verification_tier = "contract_suite"
            estimated_credits_saved = 5
        elif prob < 0.80:
            risk_tier = "HIGH"
            verification_tier = "full_e2e_sandbox"
            estimated_credits_saved = 12
        else:
            risk_tier = "CRITICAL"
            verification_tier = "full_e2e_sandbox"
            estimated_credits_saved = 18

        # Per-feature log-odds attributions from calibrated linear surrogate for crisp explainability
        z = (x[0] - self.logistic_model.mean_) / self.logistic_model.std_
        contributions = [
            {
                "feature": name,
                "label": FEATURE_LABELS[name],
                "value": round(float(x[0, idx]), 4),
                "log_odds_contribution": round(float(z[idx] * self.logistic_model.weights_[idx]), 4),
            }
            for idx, name in enumerate(FEATURE_NAMES)
        ]
        contributions.sort(key=lambda item: abs(item["log_odds_contribution"]), reverse=True)

        return {
            "model_used": self.selected_model_name,
            "regression_probability": round(prob, 4),
            "model_probabilities": {
                "logistic_regression": round(lr_prob, 4),
                "gbdt_ensemble": round(gbdt_prob, 4),
            },
            "risk_tier": risk_tier,
            "recommended_verification_tier": verification_tier,
            "estimated_credits_saved": estimated_credits_saved,
            "top_contributors": contributions[:5],
        }
