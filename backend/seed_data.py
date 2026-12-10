"""Seed ContractMesh by parsing real demo_repos/ SQL + FastAPI + TypeScript codebases."""

from pathlib import Path

from backend.database import Database
from backend.services import ContractMeshService

DEMO_REPOS_DIR = Path(__file__).resolve().parent.parent / "demo_repos"


def seed_database(db: Database, service: ContractMeshService, force_reset: bool = False) -> dict[str, int]:
    with db.transaction(immediate=True) as conn:
        if force_reset:
            conn.execute("DELETE FROM ml_feedback_events;")
            conn.execute("DELETE FROM plan_audit_logs;")
            conn.execute("DELETE FROM change_plans;")
            conn.execute("DELETE FROM contract_edges;")
            conn.execute("DELETE FROM contract_nodes;")
            conn.execute("DELETE FROM apps;")

        existing_apps = conn.execute("SELECT COUNT(*) AS cnt FROM apps").fetchone()["cnt"]
        if existing_apps > 0 and not force_reset:
            plan_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM change_plans").fetchone()["cnt"]
            return {"apps": existing_apps, "plans": plan_cnt}

    # Ingest real on-disk full-stack repositories through code_parser.py
    repos = [
        {
            "app_id": "app_invoiceflow",
            "folder": "invoiceflow",
            "name": "InvoiceFlow SaaS",
            "description": "Multi-tenant B2B invoicing & Stripe billing web app parsed directly from schema.sql, api.py, and frontend.ts.",
            "stack_summary": "SQLite/SQL + FastAPI/Pydantic + TypeScript",
        },
        {
            "app_id": "app_clinicbook",
            "folder": "clinicbook",
            "name": "ClinicBook Portal",
            "description": "Patient appointment booking & telehealth scheduling app parsed directly from schema.sql, api.py, and frontend.ts.",
            "stack_summary": "SQLite/SQL + FastAPI/Pydantic + TypeScript",
        },
    ]

    for repo in repos:
        repo_dir = DEMO_REPOS_DIR / repo["folder"]
        service.ingest_code_bundle(
            app_id=repo["app_id"],
            name=repo["name"],
            description=repo["description"],
            stack_summary=repo["stack_summary"],
            schema_sql=(repo_dir / "schema.sql").read_text(encoding="utf-8"),
            api_py=(repo_dir / "api.py").read_text(encoding="utf-8"),
            frontend_ts=(repo_dir / "frontend.ts").read_text(encoding="utf-8"),
        )

    # Seed realistic pre-analyzed multi-agent plans
    demo_plans = [
        {
            "app_id": "app_invoiceflow",
            "title": "Add optional discount_code to invoices",
            "prompt_intent": "User prompt: 'Allow optional promo/discount codes on invoices without breaking existing checkout flows.'",
            "proposing_agent": "database_agent",
            "base_snapshot_version": 1,
            "idempotency_key": "seed_mesh_safe_discount_code",
            "proposed_changes": [
                {
                    "target_node_key": "db:invoices",
                    "operation": "add_field",
                    "field_name": "discount_code",
                    "new_type": "string",
                    "required": False,
                }
            ],
        },
        {
            "app_id": "app_invoiceflow",
            "title": "Rename amount_cents -> total_minor_units & change due_date type",
            "prompt_intent": "User prompt: 'Standardize billing amounts to total_minor_units and store due_date as unix integer.'",
            "proposing_agent": "backend_agent",
            "base_snapshot_version": 1,
            "idempotency_key": "seed_mesh_breaking_rename",
            "proposed_changes": [
                {
                    "target_node_key": "db:invoices",
                    "operation": "rename_field",
                    "field_name": "amount_cents",
                    "new_field_name": "total_minor_units",
                },
                {
                    "target_node_key": "db:invoices",
                    "operation": "change_type",
                    "field_name": "due_date",
                    "new_type": "integer",
                },
            ],
        },
        {
            "app_id": "app_invoiceflow",
            "title": "Make tax_id NOT NULL without backfill (Dry-Run Fail Demo)",
            "prompt_intent": "User prompt: 'Make tax_id required on every invoice immediately.'",
            "proposing_agent": "database_agent",
            "base_snapshot_version": 1,
            "idempotency_key": "seed_mesh_unsafe_not_null",
            "proposed_changes": [
                {
                    "target_node_key": "db:invoices",
                    "operation": "make_required",
                    "field_name": "tax_id",
                }
            ],
        },
        {
            "app_id": "app_clinicbook",
            "title": "Make insurance_policy_no required with default backfill",
            "prompt_intent": "User prompt: 'Require insurance policy numbers on appointments, defaulting legacy rows to SELF_PAY.'",
            "proposing_agent": "database_agent",
            "base_snapshot_version": 1,
            "idempotency_key": "seed_mesh_clinic_backfill",
            "proposed_changes": [
                {
                    "target_node_key": "db:appointments",
                    "operation": "make_required",
                    "field_name": "insurance_policy_no",
                    "default_value": "SELF_PAY",
                }
            ],
        },
    ]

    for p in demo_plans:
        service.create_and_analyze_plan(**p)

    return {"apps": len(repos), "plans": len(demo_plans)}
