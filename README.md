# ContractMesh (ContractSync v2)

**Cross-Layer Contract Graph, Real Static Code Parser, Live SQLite Dry-Run Patch Compiler, Transactional State Machine, and Multi-Model ML Regression-Risk Engine for Multi-Agent App Builds**

ContractMesh is a pre-execution architectural coordination and verification control plane built for multi-agent full-stack software platforms (such as Emergent's Planning, Database, Backend, Frontend, and Testing agents).

## Key Capabilities

1. **Real Multi-Layer Static Code Ingestion (`backend/code_parser.py`)**: Deterministically parses SQL DDL (`schema.sql`), Python FastAPI/Pydantic AST (`api.py`), and TypeScript interfaces/`fetch()` calls (`frontend.ts`) into typed contract nodes and directed dependency edges (`foreign_key`, `reads_table`, `writes_table`, `calls_endpoint`). Includes two on-disk demo repositories (`demo_repos/invoiceflow/`, `demo_repos/clinicbook/`) and a live `POST /api/apps/ingest` endpoint.
2. **Deterministic Cross-Layer Graph Engine (`backend/graph_engine.py`)**: Enforces DAG integrity via 3-color DFS cycle detection, computes transitive blast radius via reverse-dependency BFS, classifies contract diffs (`BREAKING`, `WARNING`, `SAFE`), generates bottom-up patch order (`database_agent -> backend_agent -> frontend_agent`) via Kahn's topological sort, and extracts 14 structural ML features.
3. **Deterministic Patch Compiler & Live In-Memory SQLite Dry-Run (`backend/patch_compiler.py`)**: Compiles SQL expand-contract migrations + rollback SQL and unified Python/TypeScript diffs, then executes the real `schema.sql`, realistic seeded rows (including `NULL` edge-case rows), and compiled SQL migration inside an ephemeral `:memory:` SQLite transaction to catch unsafe `NOT NULL` constraints deterministically before rollout.
4. **Transactional State Machine & Optimistic Concurrency (`backend/services.py`, `backend/database.py`)**: Enforces `DRAFT -> ANALYZED -> APPROVED -> EXECUTING -> VERIFIED / ROLLED_BACK / REJECTED` inside SQLite WAL `BEGIN IMMEDIATE` transactions with `snapshot_version` optimistic locking (`HTTP 409 Conflict` on concurrent stale writes), `Idempotency-Key` replay protection, automatic pre-`VERIFIED` dry-run gating, and lossless rollback.
5. **3-Model ML Regression-Risk Engine & Feedback Loop (`backend/ml_risk_model.py`)**: Benchmarks **Static Rule Baseline**, **L2-Regularized Logistic Regression** (SciPy L-BFGS-B), and **Gradient Boosted Decision Trees** (pure-NumPy log-loss GBDT) via 5-fold stratified CV on 600 samples + live `ml_feedback_events` retraining (`POST /api/ml/retrain`).

---

## Quick Start (Local Setup & Run)

No registration, database server, or external API keys required.

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # Optional
uvicorn backend.main:app --reload --port 8000
```

Open **http://localhost:8000** (OpenAPI docs at **http://localhost:8000/docs**).

---

## Running All 6 Test Suites (18 Tests)

```bash
python3 -m unittest discover -s tests -v
```

Covers static code parsing (`test_code_parser.py`), graph algorithms (`test_graph_engine.py`), patch compilation & failing/passing SQLite dry-runs (`test_patch_compiler.py`), 3-model ML CV & feedback retraining (`test_ml_risk_model.py`), end-to-end API lifecycle (`test_api_integration.py`), and a true 6-thread optimistic-locking race test (`test_concurrency.py`).

---

## 3-Minute Demo Walkthrough

1. **Guided Demo Tour (Tab 1)**: Open `http://localhost:8000` and click **Guided Demo Tour** to inspect the parsed **InvoiceFlow SaaS** `Database -> Backend API -> Frontend UI` graph with blast-radius highlighting and numbered topological patch order.
2. **Live SQLite Dry-Run Failure & Patch Diffs (Tab 2)**: Select **"Make tax_id NOT NULL without backfill (Dry-Run Fail Demo)"** and click **Run Live SQLite Dry-Run** to watch the ephemeral SQLite sandbox fail with `NOT NULL constraint failed` on seeded NULL rows. Then switch to **ClinicBook Portal** and run dry-run on the backfilled `insurance_policy_no` plan to see it **PASS**, inspect compiled SQL/Python/TS diffs, click **Simulate 409 Conflict**, and execute `Approve -> Execute -> Verify -> Rollback`.
3. **Live Real Code Ingestion (Tab 3)**: Open **3. Ingest Real Code**, edit or keep the *TaskPulse Mini-SaaS* SQL + FastAPI + TypeScript panes, and click **Parse & Register App** to watch the contract graph auto-extract live.
4. **3-Model ML Benchmark & Feedback Retraining (Tab 4)**: Inspect 5-fold CV ROC-AUC, F1, Brier score, and inference latency across all 3 models, run the What-If simulator, and click **Retrain on Feedback** to merge your dry-run/rollback outcomes into the model.
