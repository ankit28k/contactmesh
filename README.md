# ContractMesh

**Cross-Layer Contract Graph, Static Code Parser, Live SQLite Dry-Run Patch Compiler, Transactional State Machine, and Multi-Model ML Regression-Risk Engine**

ContractMesh is a pre-execution architectural coordination and verification control plane for full-stack applications. It statically parses SQL schemas, FastAPI/Pydantic endpoints, and TypeScript frontends into a live dependency graph, computes cross-layer blast radius before changes run, compiles SQL/Python/TypeScript diffs, verifies migrations inside an ephemeral `:memory:` SQLite sandbox, and predicts regression risk using a multi-model ML pipeline.

## Key Capabilities

1. **Multi-Layer Static Code Parser (`backend/code_parser.py`)**: Deterministically parses SQL DDL (`schema.sql`), Python FastAPI/Pydantic AST (`api.py`), and TypeScript interfaces/`fetch()` calls (`frontend.ts`) into typed contract nodes and directed dependency edges (`foreign_key`, `reads_table`, `writes_table`, `calls_endpoint`). Includes two on-disk demo repositories (`demo_repos/invoiceflow/`, `demo_repos/clinicbook/`) and a live `POST /api/apps/ingest` endpoint.
2. **Deterministic Cross-Layer Graph Engine (`backend/graph_engine.py`)**: Enforces DAG integrity via 3-color DFS cycle detection, computes transitive blast radius via reverse-dependency BFS, classifies contract diffs (`BREAKING`, `WARNING`, `SAFE`), generates bottom-up execution order (`database_agent -> backend_agent -> frontend_agent`) via Kahn's topological sort, and extracts 14 structural ML features.
3. **Patch Compiler & Live In-Memory SQLite Dry-Run (`backend/patch_compiler.py`)**: Compiles SQL expand-contract migrations + rollback SQL and unified Python/TypeScript diffs, then executes the real `schema.sql`, realistic seeded rows (including `NULL` edge-case rows), and compiled SQL migration inside an ephemeral `:memory:` SQLite transaction to catch unsafe `NOT NULL` constraints deterministically before rollout.
4. **Transactional State Machine & Optimistic Concurrency (`backend/services.py`, `backend/database.py`)**: Enforces `DRAFT -> ANALYZED -> APPROVED -> EXECUTING -> VERIFIED / ROLLED_BACK / REJECTED` inside SQLite WAL `BEGIN IMMEDIATE` transactions with `snapshot_version` optimistic locking (`HTTP 409 Conflict` on concurrent stale writes), `Idempotency-Key` replay protection, automatic pre-`VERIFIED` dry-run gating, and lossless snapshot rollback.
5. **3-Model ML Regression-Risk Engine & Feedback Loop (`backend/ml_risk_model.py`)**: Benchmarks a **Static Rule Baseline**, **L2-Regularized Logistic Regression** (SciPy L-BFGS-B), and **Gradient Boosted Decision Trees** (pure-NumPy log-loss GBDT) via 5-fold stratified CV on 600 samples, plus online retraining from live dry-run and rollback outcomes (`POST /api/ml/retrain`).

## Quick Start (Local Setup & Run)

No registration, external database server, or API keys required.

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # Optional
uvicorn backend.main:app --reload --port 8000
```

Open **http://127.0.0.1:8000** (interactive OpenAPI docs at **http://127.0.0.1:8000/docs**).

## Running Tests (6 Suites, 18 Tests)

```bash
python3 -m unittest discover -s tests -v
```

- `test_code_parser.py` — 3-layer static parsing, FK extraction, and syntax error handling.
- `test_graph_engine.py` — DFS cycle detection, BFS blast radius, Kahn's topological sort, 14 ML features, and type widening vs. narrowing.
- `test_patch_compiler.py` — SQL/Python/TS diff generation, deterministic failing `NOT NULL` dry-run on `NULL` rows, and passing backfilled dry-run.
- `test_ml_risk_model.py` — 3-model 5-fold CV benchmark, risk monotonicity, and online feedback retraining.
- `test_api_integration.py` — Live code ingestion, full plan lifecycle, `Idempotency-Key` replay, lossless rollback, stale `409`, and Pydantic `422`.
- `test_concurrency.py` — 6-thread synchronized `threading.Barrier` race confirming strictly 1 `HTTP 200` winner and 5 `HTTP 409` conflicts.

## ML Benchmark (5-Fold Stratified CV, n = 600)

| Model | ROC-AUC | F1 | Brier Score | Avg Latency |
| --- | --- | --- | --- | --- |
| Static Rule Baseline (`breaking_changes >= 1`) | 0.6613 | 0.7932 | 0.2147 | 0.0001 ms |
| **L2-Regularized Logistic Regression (Selected)** | **0.8937** | **0.8649** | **0.1256** | **0.0002 ms** |
| NumPy Log-Loss GBDT Ensemble | 0.8881 | 0.8582 | 0.1288 | 0.0167 ms |

## Key API Endpoints

- `GET /api/health` — Service health, selected ML model, and CV ROC-AUC.
- `GET /api/apps`, `GET /api/apps/{app_id}`, `POST /api/apps/ingest` — Graph inspection and live 3-layer code parsing.
- `GET /api/plans`, `POST /api/plans` — Plan analysis, patch compilation, and ML scoring (`Idempotency-Key` + `409` optimistic lock).
- `POST /api/plans/{plan_id}/dry-run` — Live `:memory:` SQLite migration dry-run and ML feedback logging.
- `POST /api/plans/{plan_id}/transition` — Atomic FSM transitions (`APPROVED`, `EXECUTING`, `VERIFIED`, `ROLLED_BACK`, `REJECTED`).
- `GET /api/ml/evaluation`, `POST /api/ml/predict`, `POST /api/ml/retrain` — 3-model CV benchmark, what-if scoring, and online feedback retraining.

## 3-Minute Demo Walkthrough

1. **Contract Graph Explorer (Tab 1)**: Click **Guided Demo Tour** to inspect the parsed **InvoiceFlow SaaS** `Database -> Backend API -> Frontend UI` graph with blast-radius highlighting and numbered topological patch order.
2. **Live SQLite Dry-Run & Diffs (Tab 2)**: Select **"Make tax_id NOT NULL without backfill (Dry-Run Fail Demo)"** and click **Run Live SQLite Dry-Run** to see the ephemeral SQLite sandbox fail with `NOT NULL constraint failed` on seeded `NULL` rows. Switch to **ClinicBook Portal** to run the backfilled `insurance_policy_no` plan (**PASS**), inspect SQL/Python/TS diffs, click **Simulate 409 Conflict**, and step through `Approve -> Execute -> Verify -> Rollback`.
3. **Live Code Ingestion (Tab 3)**: Edit or keep the *TaskPulse Mini-SaaS* SQL + FastAPI + TypeScript panes and click **Parse & Register App** to auto-extract a live contract graph.
4. **ML Benchmark & Retraining (Tab 4)**: Inspect 5-fold CV metrics, test the What-If simulator, and click **Retrain on Feedback** to merge live dry-run and rollback outcomes into the model.

## Future Scope

- **Expanded Static Extractors**: Parsers for Prisma, SQLAlchemy ORM models, OpenAPI specifications, and React Query / Axios hooks to ingest arbitrary repositories automatically.
- **CI/CD & Production Telemetry**: Automatic pull-request gating and continuous retraining on real CI/sandbox outcomes.
- **Multi-Tenant PostgreSQL Scaling**: PostgreSQL storage with row-level optimistic locking and OAuth/JWT tenant isolation.
