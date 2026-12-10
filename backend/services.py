"""Transactional Change-Plan State Machine, Live Dry-Run Orchestrator & ML Feedback Service."""

from datetime import datetime, timezone
import json
import sqlite3
from typing import Any
import uuid

from backend.code_parser import CodeParseError, parse_code_bundle
from backend.database import Database
from backend.graph_engine import ContractGraphEngine, apply_changes_to_node_fields
from backend.ml_risk_model import RegressionRiskEngine
from backend.patch_compiler import compile_patches, run_sqlite_dry_run

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"ANALYZED", "REJECTED"},
    "ANALYZED": {"APPROVED", "REJECTED"},
    "APPROVED": {"EXECUTING", "REJECTED"},
    "EXECUTING": {"VERIFIED", "ROLLED_BACK"},
    "VERIFIED": {"ROLLED_BACK"},
    "ROLLED_BACK": set(),
    "REJECTED": set(),
}


class ConflictError(Exception):
    """Raised on optimistic concurrency version mismatch, duplicate app, or invalid state transition."""


class NotFoundError(Exception):
    """Raised when a requested app or change plan does not exist."""


class ValidationError(Exception):
    """Raised when proposed changes or source bundles fail validation."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ContractMeshService:
    """Coordinates code ingestion, deterministic analysis, patch compilation,
    live SQLite dry-runs, atomic state transitions, and ML feedback retraining.
    """

    def __init__(self, db: Database, risk_engine: RegressionRiskEngine) -> None:
        self.db = db
        self.risk_engine = risk_engine

    def _load_app_graph(
        self, conn: Any, app_id: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        app_row = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
        if not app_row:
            raise NotFoundError(f"App '{app_id}' not found.")

        node_rows = conn.execute(
            "SELECT * FROM contract_nodes WHERE app_id = ? ORDER BY layer, node_key", (app_id,)
        ).fetchall()
        edge_rows = conn.execute(
            "SELECT * FROM contract_edges WHERE app_id = ? ORDER BY source_node_key, target_node_key", (app_id,)
        ).fetchall()

        nodes = [
            {
                "id": r["id"],
                "app_id": r["app_id"],
                "node_key": r["node_key"],
                "layer": r["layer"],
                "node_type": r["node_type"],
                "owner_agent": r["owner_agent"],
                "source_file": r["source_file"],
                "fields": json.loads(r["schema_json"]),
                "historical_failure_rate": r["historical_failure_rate"],
                "updated_at": r["updated_at"],
            }
            for r in node_rows
        ]
        edges = [
            {
                "id": r["id"],
                "app_id": r["app_id"],
                "source_node_key": r["source_node_key"],
                "target_node_key": r["target_node_key"],
                "relation_type": r["relation_type"],
                "contract_fields": json.loads(r["contract_fields_json"]),
            }
            for r in edge_rows
        ]
        app_dict = dict(app_row)
        app_dict["source_bundle"] = json.loads(app_dict.pop("source_bundle_json", "{}") or "{}")
        return app_dict, nodes, edges

    def _serialize_plan(self, row: Any, audit_logs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        plan = {
            "id": row["id"],
            "app_id": row["app_id"],
            "title": row["title"],
            "prompt_intent": row["prompt_intent"],
            "proposing_agent": row["proposing_agent"],
            "base_snapshot_version": row["base_snapshot_version"],
            "status": row["status"],
            "proposed_changes": json.loads(row["proposed_changes_json"]),
            "analysis": json.loads(row["analysis_json"]) if row["analysis_json"] else None,
            "compiled_patches": json.loads(row["compiled_patches_json"]) if row["compiled_patches_json"] else None,
            "dry_run_result": json.loads(row["dry_run_result_json"]) if row["dry_run_result_json"] else None,
            "risk_score": row["risk_score"],
            "risk_tier": row["risk_tier"],
            "verification_tier": row["verification_tier"],
            "estimated_credits_saved": row["estimated_credits_saved"],
            "idempotency_key": row["idempotency_key"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if audit_logs is not None:
            plan["audit_logs"] = audit_logs
        return plan

    def _get_audit_logs(self, conn: Any, plan_id: str) -> list[dict[str, Any]]:
        rows = conn.execute("SELECT * FROM plan_audit_logs WHERE plan_id = ? ORDER BY id ASC", (plan_id,)).fetchall()
        return [dict(r) for r in rows]

    def ingest_code_bundle(
        self,
        *,
        name: str,
        description: str,
        stack_summary: str,
        schema_sql: str,
        api_py: str,
        frontend_ts: str,
        app_id: str | None = None,
    ) -> dict[str, Any]:
        """Parse raw SQL + FastAPI + TypeScript files and register a full ContractMesh app."""
        try:
            parsed = parse_code_bundle(schema_sql, api_py, frontend_ts)
        except CodeParseError as exc:
            raise ValidationError(str(exc)) from exc

        engine = ContractGraphEngine(parsed["nodes"], parsed["edges"])
        cycles = engine.detect_cycles()
        if cycles:
            raise ValidationError(f"Circular dependency detected in parsed graph: {cycles[0]}")

        now = _utc_now()
        aid = app_id or f"app_{uuid.uuid4().hex[:8]}"
        bundle = {"schema_sql": schema_sql, "api_py": api_py, "frontend_ts": frontend_ts}

        try:
            with self.db.transaction(immediate=True) as conn:
                conn.execute(
                    """
                    INSERT INTO apps (id, name, description, stack_summary, snapshot_version, source_bundle_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (aid, name, description, stack_summary, json.dumps(bundle), now, now),
                )
                for node in parsed["nodes"]:
                    conn.execute(
                        """
                        INSERT INTO contract_nodes (
                            id, app_id, node_key, layer, node_type, owner_agent,
                            schema_json, source_file, historical_failure_rate, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"node_{uuid.uuid4().hex[:10]}",
                            aid,
                            node["node_key"],
                            node["layer"],
                            node["node_type"],
                            node["owner_agent"],
                            json.dumps(node["fields"]),
                            node.get("source_file", ""),
                            node.get("historical_failure_rate", 0.08),
                            now,
                        ),
                    )
                for edge in parsed["edges"]:
                    conn.execute(
                        """
                        INSERT INTO contract_edges (
                            id, app_id, source_node_key, target_node_key, relation_type, contract_fields_json
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"edge_{uuid.uuid4().hex[:10]}",
                            aid,
                            edge["source_node_key"],
                            edge["target_node_key"],
                            edge["relation_type"],
                            json.dumps(edge.get("contract_fields", [])),
                        ),
                    )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"App name or node conflict: {exc}") from exc

        return {"app_id": aid, "parse_summary": parsed["parse_summary"]}

    def create_and_analyze_plan(
        self,
        *,
        app_id: str,
        title: str,
        prompt_intent: str,
        proposing_agent: str,
        base_snapshot_version: int,
        proposed_changes: list[dict[str, Any]],
        idempotency_key: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Create Change Plan, compute deterministic graph diff, compile SQL/Py/TS patches, and score ML risk."""
        with self.db.transaction(immediate=True) as conn:
            if idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM change_plans WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if existing:
                    return self._serialize_plan(existing, self._get_audit_logs(conn, existing["id"])), True

            app, nodes, edges = self._load_app_graph(conn, app_id)
            if base_snapshot_version != app["snapshot_version"]:
                raise ConflictError(
                    f"Stale snapshot version: plan targets v{base_snapshot_version}, "
                    f"but app '{app['name']}' is currently at v{app['snapshot_version']}."
                )

            engine = ContractGraphEngine(nodes, edges)
            try:
                analysis = engine.analyze_changes(proposed_changes)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc

            prediction = self.risk_engine.predict(analysis["ml_features"])
            analysis["ml_prediction"] = prediction
            patches = compile_patches(proposed_changes, app.get("source_bundle", {}), nodes)

            now = _utc_now()
            plan_id = f"plan_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO change_plans (
                    id, app_id, title, prompt_intent, proposing_agent,
                    base_snapshot_version, status, proposed_changes_json,
                    analysis_json, compiled_patches_json, risk_score, risk_tier,
                    verification_tier, estimated_credits_saved, idempotency_key,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'ANALYZED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    app_id,
                    title,
                    prompt_intent,
                    proposing_agent,
                    base_snapshot_version,
                    json.dumps(proposed_changes),
                    json.dumps(analysis),
                    json.dumps(patches),
                    prediction["regression_probability"],
                    prediction["risk_tier"],
                    prediction["recommended_verification_tier"],
                    prediction["estimated_credits_saved"],
                    idempotency_key,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO plan_audit_logs (plan_id, from_status, to_status, actor, note, created_at)
                VALUES (?, NULL, 'DRAFT', ?, 'Change plan created.', ?),
                       (?, 'DRAFT', 'ANALYZED', 'contractmesh_engine', ?, ?)
                """,
                (
                    plan_id,
                    proposing_agent,
                    now,
                    plan_id,
                    f"Analyzed {len(proposed_changes)} change(s); blast_radius={analysis['blast_radius']['blast_radius_count']}, risk={prediction['risk_tier']} ({prediction['regression_probability']:.2%}), patches compiled.",
                    now,
                ),
            )

            row = conn.execute("SELECT * FROM change_plans WHERE id = ?", (plan_id,)).fetchone()
            return self._serialize_plan(row, self._get_audit_logs(conn, plan_id)), False

    def run_dry_run_for_plan(self, plan_id: str, actor: str = "dry_run_sandbox") -> dict[str, Any]:
        """Run ephemeral :memory: SQLite migration dry-run, persist result, and log ML feedback."""
        with self.db.transaction(immediate=True) as conn:
            plan_row = conn.execute("SELECT * FROM change_plans WHERE id = ?", (plan_id,)).fetchone()
            if not plan_row:
                raise NotFoundError(f"Change plan '{plan_id}' not found.")

            app, _, _ = self._load_app_graph(conn, plan_row["app_id"])
            patches = json.loads(plan_row["compiled_patches_json"] or "{}")
            analysis = json.loads(plan_row["analysis_json"] or "{}")
            schema_sql = app.get("source_bundle", {}).get("schema_sql", "")

            result = run_sqlite_dry_run(schema_sql, patches)
            now = _utc_now()
            conn.execute(
                "UPDATE change_plans SET dry_run_result_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(result), now, plan_id),
            )
            conn.execute(
                """
                INSERT INTO plan_audit_logs (plan_id, from_status, to_status, actor, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    plan_row["status"],
                    plan_row["status"],
                    actor,
                    f"Live SQLite dry-run {'PASSED' if result['passed'] else 'FAILED'} in {result['duration_ms']}ms"
                    + (f" ({result['error']})" if result["error"] else "."),
                    now,
                ),
            )
            if "ml_features" in analysis:
                conn.execute(
                    """
                    INSERT INTO ml_feedback_events (plan_id, app_id, features_json, outcome_label, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        plan_id,
                        plan_row["app_id"],
                        json.dumps(analysis["ml_features"]),
                        0 if result["passed"] else 1,
                        "dry_run_pass" if result["passed"] else "dry_run_fail",
                        now,
                    ),
                )

            updated_row = conn.execute("SELECT * FROM change_plans WHERE id = ?", (plan_id,)).fetchone()
            return self._serialize_plan(updated_row, self._get_audit_logs(conn, plan_id))

    def transition_plan(
        self,
        *,
        plan_id: str,
        target_status: str,
        actor: str,
        note: str = "",
        expected_snapshot_version: int | None = None,
    ) -> dict[str, Any]:
        """Execute state-machine transition inside BEGIN IMMEDIATE with optimistic lock & auto dry-run check."""
        with self.db.transaction(immediate=True) as conn:
            plan_row = conn.execute("SELECT * FROM change_plans WHERE id = ?", (plan_id,)).fetchone()
            if not plan_row:
                raise NotFoundError(f"Change plan '{plan_id}' not found.")

            current_status = plan_row["status"]
            if target_status not in ALLOWED_TRANSITIONS.get(current_status, set()):
                raise ConflictError(
                    f"Invalid state transition: '{current_status}' -> '{target_status}'. "
                    f"Allowed: {sorted(ALLOWED_TRANSITIONS.get(current_status, set())) or 'none (terminal)'}."
                )

            app, nodes, _ = self._load_app_graph(conn, plan_row["app_id"])
            analysis = json.loads(plan_row["analysis_json"] or "{}")
            now = _utc_now()

            if target_status == "EXECUTING":
                check_ver = expected_snapshot_version if expected_snapshot_version is not None else plan_row["base_snapshot_version"]
                if check_ver != app["snapshot_version"]:
                    raise ConflictError(
                        f"Optimistic lock failed: expected snapshot v{check_ver}, "
                        f"but concurrent agent already advanced app to v{app['snapshot_version']}."
                    )

                snapshot_before = {n["node_key"]: n["fields"] for n in nodes}
                proposed_changes = json.loads(plan_row["proposed_changes_json"])
                changes_by_node: dict[str, list[dict[str, Any]]] = {}
                for ch in proposed_changes:
                    changes_by_node.setdefault(ch["target_node_key"], []).append(ch)

                for node in nodes:
                    if node["node_key"] in changes_by_node:
                        new_fields = apply_changes_to_node_fields(node["fields"], changes_by_node[node["node_key"]])
                        conn.execute(
                            "UPDATE contract_nodes SET schema_json = ?, updated_at = ? WHERE id = ?",
                            (json.dumps(new_fields), now, node["id"]),
                        )

                new_ver = app["snapshot_version"] + 1
                conn.execute("UPDATE apps SET snapshot_version = ?, updated_at = ? WHERE id = ?", (new_ver, now, app["id"]))
                conn.execute(
                    "UPDATE change_plans SET status = ?, previous_snapshot_json = ?, updated_at = ? WHERE id = ?",
                    (target_status, json.dumps(snapshot_before), now, plan_id),
                )
                audit_note = note or f"Applied contract changes atomically; snapshot v{app['snapshot_version']} -> v{new_ver}."

            elif target_status == "VERIFIED":
                # Automatically run live SQLite dry-run before allowing VERIFIED
                patches = json.loads(plan_row["compiled_patches_json"] or "{}")
                dry_res = run_sqlite_dry_run(app.get("source_bundle", {}).get("schema_sql", ""), patches)
                conn.execute(
                    "UPDATE change_plans SET dry_run_result_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(dry_res), now, plan_id),
                )
                if not dry_res["passed"]:
                    raise ConflictError(f"Verification blocked: SQLite dry-run failed ({dry_res['error']}).")

                conn.execute("UPDATE change_plans SET status = 'VERIFIED', updated_at = ? WHERE id = ?", (now, plan_id))
                if "ml_features" in analysis:
                    conn.execute(
                        "INSERT INTO ml_feedback_events (plan_id, app_id, features_json, outcome_label, source, created_at) VALUES (?, ?, ?, 0, 'verified', ?)",
                        (plan_id, plan_row["app_id"], json.dumps(analysis["ml_features"]), now),
                    )
                audit_note = note or f"Verified cleanly via live SQLite dry-run ({dry_res['duration_ms']}ms)."

            elif target_status == "ROLLED_BACK":
                prev_raw = plan_row["previous_snapshot_json"]
                if prev_raw:
                    prev_snapshot = json.loads(prev_raw)
                    for node in nodes:
                        if node["node_key"] in prev_snapshot:
                            conn.execute(
                                "UPDATE contract_nodes SET schema_json = ?, updated_at = ? WHERE id = ?",
                                (json.dumps(prev_snapshot[node["node_key"]]), now, node["id"]),
                            )
                    new_ver = app["snapshot_version"] + 1
                    conn.execute("UPDATE apps SET snapshot_version = ?, updated_at = ? WHERE id = ?", (new_ver, now, app["id"]))
                    audit_note = note or f"Rolled back contract schemas losslessly; snapshot advanced to v{new_ver}."
                else:
                    audit_note = note or "Marked rolled back."

                conn.execute("UPDATE change_plans SET status = 'ROLLED_BACK', updated_at = ? WHERE id = ?", (now, plan_id))
                if "ml_features" in analysis:
                    conn.execute(
                        "INSERT INTO ml_feedback_events (plan_id, app_id, features_json, outcome_label, source, created_at) VALUES (?, ?, ?, 1, 'rollback', ?)",
                        (plan_id, plan_row["app_id"], json.dumps(analysis["ml_features"]), now),
                    )
            else:
                conn.execute("UPDATE change_plans SET status = ?, updated_at = ? WHERE id = ?", (target_status, now, plan_id))
                audit_note = note or f"Transitioned {current_status} -> {target_status}."

            conn.execute(
                "INSERT INTO plan_audit_logs (plan_id, from_status, to_status, actor, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (plan_id, current_status, target_status, actor, audit_note, now),
            )
            updated = conn.execute("SELECT * FROM change_plans WHERE id = ?", (plan_id,)).fetchone()
            return self._serialize_plan(updated, self._get_audit_logs(conn, plan_id))

    def get_plan(self, plan_id: str) -> dict[str, Any]:
        with self.db.read_connection() as conn:
            row = conn.execute("SELECT * FROM change_plans WHERE id = ?", (plan_id,)).fetchone()
            if not row:
                raise NotFoundError(f"Change plan '{plan_id}' not found.")
            return self._serialize_plan(row, self._get_audit_logs(conn, plan_id))

    def list_plans(self, app_id: str | None = None) -> list[dict[str, Any]]:
        with self.db.read_connection() as conn:
            if app_id:
                rows = conn.execute(
                    "SELECT * FROM change_plans WHERE app_id = ? ORDER BY created_at DESC", (app_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM change_plans ORDER BY created_at DESC").fetchall()
            return [self._serialize_plan(r, self._get_audit_logs(conn, r["id"])) for r in rows]

    def retrain_ml_from_feedback(self) -> dict[str, Any]:
        """Retrain all ML models incorporating observed dry-run & rollback outcomes."""
        with self.db.read_connection() as conn:
            rows = conn.execute("SELECT features_json, outcome_label FROM ml_feedback_events ORDER BY id ASC").fetchall()
        feedback_rows = [(json.loads(r["features_json"]), int(r["outcome_label"])) for r in rows]
        report = self.risk_engine.train_and_evaluate(feedback_rows=feedback_rows)
        return report
