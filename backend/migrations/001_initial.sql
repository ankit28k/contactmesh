-- ContractMesh Relational Schema (SQLite 3 with WAL, foreign keys & check constraints)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS apps (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    stack_summary TEXT NOT NULL,
    snapshot_version INTEGER NOT NULL DEFAULT 1 CHECK (snapshot_version >= 1),
    source_bundle_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contract_nodes (
    id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    node_key TEXT NOT NULL,
    layer TEXT NOT NULL CHECK (layer IN ('database', 'api', 'frontend')),
    node_type TEXT NOT NULL CHECK (node_type IN ('table', 'endpoint', 'component', 'hook')),
    owner_agent TEXT NOT NULL CHECK (owner_agent IN ('database_agent', 'backend_agent', 'frontend_agent', 'planning_agent')),
    schema_json TEXT NOT NULL,
    source_file TEXT NOT NULL DEFAULT '',
    historical_failure_rate REAL NOT NULL DEFAULT 0.05 CHECK (historical_failure_rate >= 0.0 AND historical_failure_rate <= 1.0),
    updated_at TEXT NOT NULL,
    UNIQUE (app_id, node_key),
    FOREIGN KEY (app_id) REFERENCES apps(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contract_edges (
    id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    source_node_key TEXT NOT NULL,
    target_node_key TEXT NOT NULL,
    relation_type TEXT NOT NULL CHECK (relation_type IN ('reads_table', 'writes_table', 'calls_endpoint', 'renders_type', 'foreign_key', 'depends_on')),
    contract_fields_json TEXT NOT NULL,
    UNIQUE (app_id, source_node_key, target_node_key, relation_type),
    FOREIGN KEY (app_id) REFERENCES apps(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS change_plans (
    id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    title TEXT NOT NULL,
    prompt_intent TEXT NOT NULL,
    proposing_agent TEXT NOT NULL CHECK (proposing_agent IN ('database_agent', 'backend_agent', 'frontend_agent', 'planning_agent')),
    base_snapshot_version INTEGER NOT NULL CHECK (base_snapshot_version >= 1),
    status TEXT NOT NULL CHECK (status IN ('DRAFT', 'ANALYZED', 'APPROVED', 'EXECUTING', 'VERIFIED', 'ROLLED_BACK', 'REJECTED')),
    proposed_changes_json TEXT NOT NULL,
    analysis_json TEXT,
    compiled_patches_json TEXT,
    dry_run_result_json TEXT,
    risk_score REAL CHECK (risk_score IS NULL OR (risk_score >= 0.0 AND risk_score <= 1.0)),
    risk_tier TEXT CHECK (risk_tier IS NULL OR risk_tier IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    verification_tier TEXT CHECK (verification_tier IS NULL OR verification_tier IN ('fast_lint', 'contract_suite', 'full_e2e_sandbox')),
    estimated_credits_saved INTEGER DEFAULT 0 CHECK (estimated_credits_saved >= 0),
    previous_snapshot_json TEXT,
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (app_id) REFERENCES apps(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS plan_audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES change_plans(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ml_feedback_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    app_id TEXT NOT NULL,
    features_json TEXT NOT NULL,
    outcome_label INTEGER NOT NULL CHECK (outcome_label IN (0, 1)),
    source TEXT NOT NULL CHECK (source IN ('dry_run_fail', 'dry_run_pass', 'rollback', 'verified')),
    created_at TEXT NOT NULL,
    FOREIGN KEY (plan_id) REFERENCES change_plans(id) ON DELETE CASCADE,
    FOREIGN KEY (app_id) REFERENCES apps(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_nodes_app ON contract_nodes(app_id);
CREATE INDEX IF NOT EXISTS idx_edges_app ON contract_edges(app_id);
CREATE INDEX IF NOT EXISTS idx_plans_app_status ON change_plans(app_id, status);
CREATE INDEX IF NOT EXISTS idx_audit_plan ON plan_audit_logs(plan_id);
CREATE INDEX IF NOT EXISTS idx_feedback_plan ON ml_feedback_events(plan_id);
