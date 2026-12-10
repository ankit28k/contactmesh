"""Multi-layer static code parser for SQL DDL, FastAPI/Pydantic Python AST, and TypeScript."""

import ast
import re
from typing import Any


class CodeParseError(Exception):
    """Raised when submitted SQL, Python, or TypeScript source cannot be parsed."""


SQL_TYPE_MAP = {
    "TEXT": "string",
    "VARCHAR": "string",
    "CHAR": "string",
    "INTEGER": "integer",
    "INT": "integer",
    "BIGINT": "integer",
    "REAL": "float",
    "FLOAT": "float",
    "DOUBLE": "float",
    "NUMERIC": "float",
    "BOOLEAN": "boolean",
    "BOOL": "boolean",
    "DATE": "date",
    "TIMESTAMP": "timestamp",
    "DATETIME": "timestamp",
}

PY_TYPE_MAP = {
    "str": "string",
    "int": "integer",
    "float": "float",
    "bool": "boolean",
}

TS_TYPE_MAP = {
    "string": "string",
    "number": "float",
    "boolean": "boolean",
}


def parse_sql_schema(schema_sql: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse CREATE TABLE DDL statements into database contract nodes and FK edges."""
    table_pattern = re.compile(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z_][a-zA-Z0-9_]*)\s*\((.*?)\)\s*;",
        re.IGNORECASE | re.DOTALL,
    )
    matches = list(table_pattern.finditer(schema_sql))
    if not matches:
        raise CodeParseError("SQL parser found no valid CREATE TABLE (...); statements.")

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    table_names: set[str] = set()

    for m in matches:
        table_name = m.group(1).strip()
        table_names.add(table_name)
        body = m.group(2)
        fields: dict[str, dict[str, Any]] = {}

        for raw_line in body.split(","):
            line = raw_line.strip()
            if not line or line.upper().startswith(("PRIMARY KEY", "FOREIGN KEY", "UNIQUE", "CHECK", "CONSTRAINT")):
                fk_tbl = re.search(
                    r"FOREIGN\s+KEY\s*\(([a-zA-Z_][a-zA-Z0-9_]*)\)\s+REFERENCES\s+([a-zA-Z_][a-zA-Z0-9_]*)",
                    line,
                    re.IGNORECASE,
                )
                if fk_tbl:
                    col_name, ref_table = fk_tbl.group(1), fk_tbl.group(2)
                    edges.append(
                        {
                            "source_node_key": f"db:{table_name}",
                            "target_node_key": f"db:{ref_table}",
                            "relation_type": "foreign_key",
                            "contract_fields": [col_name],
                        }
                    )
                continue

            tokens = line.split()
            if len(tokens) < 2:
                continue
            col_name = tokens[0].strip('"`[]')
            raw_type = re.sub(r"\(.*\)", "", tokens[1]).upper()
            norm_type = SQL_TYPE_MAP.get(raw_type, raw_type.lower())
            upper_line = line.upper()
            is_pk = "PRIMARY KEY" in upper_line
            not_null = "NOT NULL" in upper_line or is_pk
            default_match = re.search(r"DEFAULT\s+('[^']*'|\S+)", line, re.IGNORECASE)
            default_val = default_match.group(1) if default_match else None
            ref_match = re.search(
                r"REFERENCES\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(([a-zA-Z_][a-zA-Z0-9_]*)\)",
                line,
                re.IGNORECASE,
            )
            fk_target = None
            if ref_match:
                ref_table = ref_match.group(1)
                fk_target = f"{ref_table}.{ref_match.group(2)}"
                edges.append(
                    {
                        "source_node_key": f"db:{table_name}",
                        "target_node_key": f"db:{ref_table}",
                        "relation_type": "foreign_key",
                        "contract_fields": [col_name],
                    }
                )

            fields[col_name] = {
                "type": norm_type,
                "required": not_null,
                "nullable": not not_null,
                "default": default_val,
                "primary_key": is_pk,
                "foreign_key": fk_target,
            }

        if not fields:
            raise CodeParseError(f"Table '{table_name}' contains no parseable columns.")

        nodes.append(
            {
                "node_key": f"db:{table_name}",
                "layer": "database",
                "node_type": "table",
                "owner_agent": "database_agent",
                "source_file": "schema.sql",
                "historical_failure_rate": 0.12 if any(not f["required"] for f in fields.values()) else 0.06,
                "fields": fields,
            }
        )

    # Keep only FK edges whose target table exists
    valid_edges = [e for e in edges if e["target_node_key"].split("db:")[-1] in table_names]
    return nodes, valid_edges


def _extract_py_annotation(ann: ast.AST | None) -> tuple[str, bool]:
    """Return (normalized_type, is_nullable) from a Python AST type annotation."""
    if ann is None:
        return "string", False
    if isinstance(ann, ast.Name):
        return PY_TYPE_MAP.get(ann.id, ann.id.lower()), False
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        left_t, left_n = _extract_py_annotation(ann.left)
        right_t, right_n = _extract_py_annotation(ann.right)
        if right_t == "none":
            return left_t, True
        if left_t == "none":
            return right_t, True
        return left_t, left_n or right_n
    if isinstance(ann, ast.Constant) and ann.value is None:
        return "none", True
    if isinstance(ann, ast.Subscript) and isinstance(ann.value, ast.Name):
        if ann.value.id == "Optional":
            inner_t, _ = _extract_py_annotation(ann.slice)
            return inner_t, True
        return ann.value.id.lower(), False
    return "string", False


def parse_fastapi_backend(api_py: str, known_tables: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse FastAPI routes & Pydantic BaseModel schemas using Python AST."""
    try:
        tree = ast.parse(api_py)
    except SyntaxError as exc:
        raise CodeParseError(f"Python syntax error in api.py (line {exc.lineno}): {exc.msg}") from exc

    pydantic_models: dict[str, dict[str, dict[str, Any]]] = {}

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            base_names = {
                b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else "")
                for b in node.bases
            }
            if "BaseModel" in base_names:
                model_fields: dict[str, dict[str, Any]] = {}
                for stmt in node.body:
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                        fname = stmt.target.id
                        ftype, is_nullable = _extract_py_annotation(stmt.annotation)
                        has_default = stmt.value is not None
                        model_fields[fname] = {
                            "type": ftype,
                            "required": not (is_nullable or has_default),
                            "nullable": is_nullable,
                        }
                pydantic_models[node.name] = model_fields

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                continue
            method = dec.func.attr.upper()
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            if not dec.args or not isinstance(dec.args[0], ast.Constant) or not isinstance(dec.args[0].value, str):
                continue

            route_path = dec.args[0].value
            endpoint_key = f"api:{method} {route_path}"

            # Resolve request / response Pydantic model fields
            fields: dict[str, dict[str, Any]] = {}
            for kw in dec.keywords:
                if kw.arg == "response_model" and isinstance(kw.value, ast.Name):
                    if kw.value.id in pydantic_models:
                        fields.update(pydantic_models[kw.value.id])
            for arg in node.args.args:
                if isinstance(arg.annotation, ast.Name) and arg.annotation.id in pydantic_models:
                    fields.update(pydantic_models[arg.annotation.id])

            # Scan string constants in route body for SQL SELECT / INSERT / UPDATE statements
            seen_edges: set[tuple[str, str]] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    sql_str = sub.value
                    for sel_m in re.finditer(
                        r"SELECT\s+(.*?)\s+FROM\s+([a-zA-Z_][a-zA-Z0-9_]*)", sql_str, re.IGNORECASE
                    ):
                        cols_raw, tbl = sel_m.group(1), sel_m.group(2)
                        if tbl in known_tables and (tbl, "reads_table") not in seen_edges:
                            seen_edges.add((tbl, "reads_table"))
                            cols = [c.strip().split(".")[-1] for c in cols_raw.split(",") if c.strip() and c.strip() != "*"]
                            edges.append(
                                {
                                    "source_node_key": endpoint_key,
                                    "target_node_key": f"db:{tbl}",
                                    "relation_type": "reads_table",
                                    "contract_fields": cols,
                                }
                            )
                    for ins_m in re.finditer(
                        r"INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(([^)]+)\)", sql_str, re.IGNORECASE
                    ):
                        tbl, cols_raw = ins_m.group(1), ins_m.group(2)
                        if tbl in known_tables and (tbl, "writes_table") not in seen_edges:
                            seen_edges.add((tbl, "writes_table"))
                            cols = [c.strip() for c in cols_raw.split(",") if c.strip()]
                            edges.append(
                                {
                                    "source_node_key": endpoint_key,
                                    "target_node_key": f"db:{tbl}",
                                    "relation_type": "writes_table",
                                    "contract_fields": cols,
                                }
                            )
                    for upd_m in re.finditer(r"UPDATE\s+([a-zA-Z_][a-zA-Z0-9_]*)\s+SET\s+(.*)", sql_str, re.IGNORECASE):
                        tbl = upd_m.group(1)
                        if tbl in known_tables and (tbl, "writes_table") not in seen_edges:
                            seen_edges.add((tbl, "writes_table"))
                            cols = re.findall(r"([a-zA-Z_][a-zA-Z0-9_]*)\s*=", upd_m.group(2))
                            edges.append(
                                {
                                    "source_node_key": endpoint_key,
                                    "target_node_key": f"db:{tbl}",
                                    "relation_type": "writes_table",
                                    "contract_fields": cols,
                                }
                            )

            nodes.append(
                {
                    "node_key": endpoint_key,
                    "layer": "api",
                    "node_type": "endpoint",
                    "owner_agent": "backend_agent",
                    "source_file": "api.py",
                    "historical_failure_rate": 0.14 if method in {"POST", "PUT", "PATCH"} else 0.09,
                    "fields": fields,
                }
            )

    if not nodes:
        raise CodeParseError("FastAPI parser found no @app.<method>('/path') routes in api.py.")
    return nodes, edges


def parse_typescript_frontend(
    frontend_ts: str, known_endpoints: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse TypeScript interfaces and exported component functions with fetch() calls."""
    interfaces: dict[str, dict[str, dict[str, Any]]] = {}
    iface_pattern = re.compile(r"(?:export\s+)?interface\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{([^}]*)\}", re.DOTALL)
    for m in iface_pattern.finditer(frontend_ts):
        name, body = m.group(1), m.group(2)
        fields: dict[str, dict[str, Any]] = {}
        for line in body.splitlines():
            f_m = re.match(r"\s*([a-zA-Z_][a-zA-Z0-9_]*)(\??)\s*:\s*([a-zA-Z0-9_\[\]\s|]+);?", line)
            if f_m:
                fname, opt, raw_t = f_m.group(1), f_m.group(2), f_m.group(3).strip().split("|")[0].strip()
                fields[fname] = {
                    "type": TS_TYPE_MAP.get(raw_t.lower(), raw_t.lower()),
                    "required": opt != "?",
                    "nullable": opt == "?",
                }
        interfaces[name] = fields

    fn_pattern = re.compile(
        r"export\s+(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{",
        re.MULTILINE,
    )
    fn_matches = list(fn_pattern.finditer(frontend_ts))
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    for idx, m in enumerate(fn_matches):
        comp_name = m.group(1)
        params = m.group(2)
        start = m.end()
        end = fn_matches[idx + 1].start() if idx + 1 < len(fn_matches) else len(frontend_ts)
        body = frontend_ts[start:end]

        # Resolve fields from referenced interface in params or body
        comp_fields: dict[str, dict[str, Any]] = {}
        for iface_name, iface_fields in interfaces.items():
            if re.search(rf"\b{re.escape(iface_name)}\b", params + "\n" + body):
                comp_fields.update(iface_fields)

        # Find fetch("/api/...") calls and HTTP method
        for fetch_m in re.finditer(r'fetch\(\s*["\']([^"\']+)["\'](?:\s*,\s*\{([^}]*)\})?', body, re.DOTALL):
            url_path = fetch_m.group(1)
            opts = fetch_m.group(2) or ""
            method_m = re.search(r'method\s*:\s*["\'](GET|POST|PUT|PATCH|DELETE)["\']', opts, re.IGNORECASE)
            method = method_m.group(1).upper() if method_m else "GET"
            target_ep = f"api:{method} {url_path}"
            if target_ep in known_endpoints:
                used_fields = sorted(comp_fields.keys())
                if not used_fields:
                    used_fields = sorted(set(re.findall(r"(?:row|data|body|payload|r)\.([a-zA-Z_][a-zA-Z0-9_]*)", body)))
                edges.append(
                    {
                        "source_node_key": f"ui:{comp_name}",
                        "target_node_key": target_ep,
                        "relation_type": "calls_endpoint",
                        "contract_fields": used_fields,
                    }
                )

        nodes.append(
            {
                "node_key": f"ui:{comp_name}",
                "layer": "frontend",
                "node_type": "component",
                "owner_agent": "frontend_agent",
                "source_file": "frontend.ts",
                "historical_failure_rate": 0.08,
                "fields": comp_fields,
            }
        )

    if not nodes:
        raise CodeParseError("TypeScript parser found no exported component functions in frontend.ts.")
    return nodes, edges


def parse_code_bundle(schema_sql: str, api_py: str, frontend_ts: str) -> dict[str, Any]:
    """Parse a complete 3-layer code bundle (SQL + FastAPI + TypeScript) into a ContractMesh graph."""
    db_nodes, db_edges = parse_sql_schema(schema_sql)
    known_tables = {n["node_key"].split("db:")[-1] for n in db_nodes}

    api_nodes, api_edges = parse_fastapi_backend(api_py, known_tables)
    known_endpoints = {n["node_key"] for n in api_nodes}

    ui_nodes, ui_edges = parse_typescript_frontend(frontend_ts, known_endpoints)

    return {
        "nodes": db_nodes + api_nodes + ui_nodes,
        "edges": db_edges + api_edges + ui_edges,
        "parse_summary": {
            "tables_parsed": len(db_nodes),
            "endpoints_parsed": len(api_nodes),
            "components_parsed": len(ui_nodes),
            "edges_extracted": len(db_edges) + len(api_edges) + len(ui_edges),
        },
    }
