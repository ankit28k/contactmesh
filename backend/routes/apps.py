"""API routes for managing full-stack app snapshots, contract graphs, and live code ingestion."""

from datetime import datetime, timezone
import json
import sqlite3
import uuid
from fastapi import APIRouter, HTTPException, Request, status

from backend.graph_engine import ContractGraphEngine
from backend.models import AppCreate, CodeIngestRequest
from backend.services import ConflictError, ValidationError

router = APIRouter(prefix="/api/apps", tags=["apps"])


@router.get("")
def list_apps(request: Request) -> dict:
    db = request.app.state.db
    with db.read_connection() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.description, a.stack_summary, a.snapshot_version, a.created_at, a.updated_at,
                   (SELECT COUNT(*) FROM contract_nodes n WHERE n.app_id = a.id) AS node_count,
                   (SELECT COUNT(*) FROM contract_edges e WHERE e.app_id = a.id) AS edge_count,
                   (SELECT COUNT(*) FROM change_plans p WHERE p.app_id = a.id) AS plan_count
            FROM apps a
            ORDER BY a.created_at ASC
            """
        ).fetchall()
    return {"apps": [dict(r) for r in rows]}


@router.get("/{app_id}")
def get_app_graph(app_id: str, request: Request) -> dict:
    db = request.app.state.db
    with db.read_connection() as conn:
        app_row = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
        if not app_row:
            raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

        node_rows = conn.execute(
            "SELECT * FROM contract_nodes WHERE app_id = ? ORDER BY layer, node_key", (app_id,)
        ).fetchall()
        edge_rows = conn.execute(
            "SELECT * FROM contract_edges WHERE app_id = ? ORDER BY source_node_key, target_node_key", (app_id,)
        ).fetchall()

    app_dict = dict(app_row)
    source_bundle = json.loads(app_dict.pop("source_bundle_json", "{}") or "{}")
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

    engine = ContractGraphEngine(nodes, edges)
    cycles = engine.detect_cycles()
    return {
        "app": app_dict,
        "source_bundle": source_bundle,
        "nodes": nodes,
        "edges": edges,
        "graph_health": {
            "is_dag": len(cycles) == 0,
            "cycles": cycles,
            "layer_counts": {
                "database": sum(1 for n in nodes if n["layer"] == "database"),
                "api": sum(1 for n in nodes if n["layer"] == "api"),
                "frontend": sum(1 for n in nodes if n["layer"] == "frontend"),
            },
        },
    }


@router.post("/ingest", status_code=status.HTTP_201_CREATED)
def ingest_real_code(payload: CodeIngestRequest, request: Request) -> dict:
    """Parse real SQL + FastAPI + TypeScript source code into a live ContractMesh graph."""
    settings = request.app.state.settings
    total_size = len(payload.schema_sql) + len(payload.api_py) + len(payload.frontend_ts)
    if total_size > settings.max_code_bytes:
        raise HTTPException(status_code=400, detail=f"Code bundle exceeds {settings.max_code_bytes} byte limit.")

    service = request.app.state.service
    try:
        res = service.ingest_code_bundle(
            name=payload.name,
            description=payload.description,
            stack_summary=payload.stack_summary,
            schema_sql=payload.schema_sql,
            api_py=payload.api_py,
            frontend_ts=payload.frontend_ts,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    graph = get_app_graph(res["app_id"], request)
    graph["parse_summary"] = res["parse_summary"]
    return graph


@router.post("", status_code=status.HTTP_201_CREATED)
def create_app(payload: AppCreate, request: Request) -> dict:
    settings = request.app.state.settings
    if len(payload.nodes) > settings.max_graph_nodes:
        raise HTTPException(status_code=400, detail=f"Graph exceeds {settings.max_graph_nodes} nodes.")

    node_keys = {n.node_key for n in payload.nodes}
    for edge in payload.edges:
        if edge.source_node_key not in node_keys or edge.target_node_key not in node_keys:
            raise HTTPException(
                status_code=422,
                detail=f"Edge ({edge.source_node_key} -> {edge.target_node_key}) references an unknown node_key.",
            )

    db = request.app.state.db
    now = datetime.now(timezone.utc).isoformat()
    app_id = f"app_{uuid.uuid4().hex[:8]}"

    try:
        with db.transaction(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO apps (id, name, description, stack_summary, snapshot_version, source_bundle_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, '{}', ?, ?)
                """,
                (app_id, payload.name, payload.description, payload.stack_summary, now, now),
            )
            for node in payload.nodes:
                conn.execute(
                    """
                    INSERT INTO contract_nodes (
                        id, app_id, node_key, layer, node_type, owner_agent,
                        schema_json, source_file, historical_failure_rate, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"node_{uuid.uuid4().hex[:10]}",
                        app_id,
                        node.node_key,
                        node.layer,
                        node.node_type,
                        node.owner_agent,
                        json.dumps({k: v.model_dump() for k, v in node.fields.items()}),
                        node.source_file,
                        node.historical_failure_rate,
                        now,
                    ),
                )
            for edge in payload.edges:
                conn.execute(
                    """
                    INSERT INTO contract_edges (
                        id, app_id, source_node_key, target_node_key, relation_type, contract_fields_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"edge_{uuid.uuid4().hex[:10]}",
                        app_id,
                        edge.source_node_key,
                        edge.target_node_key,
                        edge.relation_type,
                        json.dumps(edge.contract_fields),
                    ),
                )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail=f"Integrity conflict: {exc}") from exc

    return get_app_graph(app_id, request)
