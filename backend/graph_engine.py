"""Deterministic Cross-Layer Contract Graph, Blast-Radius & 14-Feature Extractor."""

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any

LAYER_ORDER = {"database": 0, "api": 1, "frontend": 2}
SAFE_TYPE_WIDENINGS = {
    ("int", "float"),
    ("int", "real"),
    ("int", "number"),
    ("integer", "float"),
    ("integer", "real"),
    ("integer", "number"),
    ("float", "number"),
    ("varchar", "text"),
    ("varchar", "string"),
    ("text", "string"),
    ("date", "timestamp"),
    ("date", "datetime"),
}


@dataclass
class ContractViolation:
    severity: str  # "BREAKING", "WARNING", "SAFE"
    node_key: str
    consumer_node_key: str | None
    field_name: str
    operation: str
    reason: str
    required_agent: str


class ContractGraphEngine:
    """Directed dependency graph across DB -> API -> Frontend with cycle detection,
    reverse-dependency BFS blast radius, deterministic diffing, and Kahn topological sort.
    """

    def __init__(self, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> None:
        self.nodes: dict[str, dict[str, Any]] = {n["node_key"]: n for n in nodes}
        self.edges: list[dict[str, Any]] = edges
        self.dependencies: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.dependents: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for edge in edges:
            src = edge["source_node_key"]
            tgt = edge["target_node_key"]
            if src in self.nodes and tgt in self.nodes:
                self.dependencies[src].append(edge)
                self.dependents[tgt].append(edge)

    def detect_cycles(self) -> list[list[str]]:
        """Detect circular dependencies via 3-color DFS and return exact cycle paths."""
        color: dict[str, int] = {k: 0 for k in self.nodes}
        parent: dict[str, str | None] = {}
        cycles: list[list[str]] = []

        def dfs(u: str) -> None:
            color[u] = 1
            for edge in self.dependencies.get(u, []):
                v = edge["target_node_key"]
                if color[v] == 1:
                    cycle = [v, u]
                    cur = parent.get(u)
                    while cur and cur != v:
                        cycle.append(cur)
                        cur = parent.get(cur)
                    cycle.append(v)
                    cycle.reverse()
                    cycles.append(cycle)
                elif color[v] == 0:
                    parent[v] = u
                    dfs(v)
            color[u] = 2

        for key in sorted(self.nodes):
            if color[key] == 0:
                parent[key] = None
                dfs(key)
        return cycles

    def topological_patch_order(self, affected_node_keys: set[str]) -> list[str]:
        """Bottom-up execution order (providers before consumers) via Kahn's algorithm."""
        in_degree: dict[str, int] = {k: 0 for k in affected_node_keys}
        adj: dict[str, list[str]] = defaultdict(list)

        for key in affected_node_keys:
            for edge in self.dependencies.get(key, []):
                provider = edge["target_node_key"]
                if provider in affected_node_keys:
                    adj[provider].append(key)
                    in_degree[key] += 1

        ready = sorted(
            [k for k, deg in in_degree.items() if deg == 0],
            key=lambda k: (LAYER_ORDER.get(self.nodes[k]["layer"], 99), k),
        )
        queue = deque(ready)
        order: list[str] = []

        while queue:
            u = queue.popleft()
            order.append(u)
            next_ready: list[str] = []
            for v in adj[u]:
                in_degree[v] -= 1
                if in_degree[v] == 0:
                    next_ready.append(v)
            next_ready.sort(key=lambda k: (LAYER_ORDER.get(self.nodes[k]["layer"], 99), k))
            queue.extend(next_ready)

        if len(order) < len(affected_node_keys):
            remaining = sorted(
                affected_node_keys - set(order),
                key=lambda k: (LAYER_ORDER.get(self.nodes[k]["layer"], 99), k),
            )
            order.extend(remaining)
        return order

    def compute_blast_radius(self, seed_nodes: list[str]) -> dict[str, Any]:
        """BFS over reverse-dependency edges to compute transitive blast radius."""
        visited_depth: dict[str, int] = {}
        queue: deque[tuple[str, int]] = deque()
        for key in seed_nodes:
            if key in self.nodes and key not in visited_depth:
                visited_depth[key] = 0
                queue.append((key, 0))

        traversed_edges: list[dict[str, Any]] = []
        while queue:
            cur, depth = queue.popleft()
            for edge in self.dependents.get(cur, []):
                consumer = edge["source_node_key"]
                traversed_edges.append(
                    {
                        "from_provider": cur,
                        "to_consumer": consumer,
                        "relation_type": edge["relation_type"],
                        "contract_fields": edge.get("contract_fields", []),
                        "hop": depth + 1,
                    }
                )
                if consumer not in visited_depth:
                    visited_depth[consumer] = depth + 1
                    queue.append((consumer, depth + 1))

        layers_touched = sorted(
            {self.nodes[k]["layer"] for k in visited_depth},
            key=lambda layer: LAYER_ORDER.get(layer, 99),
        )
        return {
            "affected_nodes": [
                {
                    "node_key": k,
                    "layer": self.nodes[k]["layer"],
                    "node_type": self.nodes[k]["node_type"],
                    "owner_agent": self.nodes[k]["owner_agent"],
                    "hop_distance": d,
                }
                for k, d in sorted(visited_depth.items(), key=lambda x: (x[1], x[0]))
            ],
            "blast_radius_count": len(visited_depth),
            "downstream_impacted_count": max(0, len(visited_depth) - len(set(seed_nodes))),
            "cross_layer_hops": max(0, len(layers_touched) - 1),
            "layers_touched": layers_touched,
            "traversed_edges": traversed_edges,
        }

    def analyze_changes(self, proposed_changes: list[dict[str, Any]]) -> dict[str, Any]:
        """Deterministically validate proposed contract mutations and extract 14 ML features."""
        violations: list[ContractViolation] = []
        seed_nodes: list[str] = []
        nullable_to_required = 0
        type_narrowing_count = 0

        for change in proposed_changes:
            target_key = change["target_node_key"]
            if target_key not in self.nodes:
                raise ValueError(f"Unknown target_node_key: '{target_key}'")

            seed_nodes.append(target_key)
            node = self.nodes[target_key]
            fields = node.get("fields", {})
            op = change["operation"]
            fname = change["field_name"]

            direct_consumers = self.dependents.get(target_key, [])
            field_consumers = [
                e for e in direct_consumers if fname in e.get("contract_fields", []) or not e.get("contract_fields")
            ]

            if op == "add_field":
                is_req = bool(change.get("required", False))
                has_default = bool(change.get("default_value"))
                if fname in fields:
                    violations.append(
                        ContractViolation("WARNING", target_key, None, fname, op, f"Field '{fname}' already exists on '{target_key}'.", node["owner_agent"])
                    )
                elif is_req and not has_default:
                    nullable_to_required += 1
                    targets = direct_consumers if direct_consumers else [None]
                    for edge in targets:
                        c_key = edge["source_node_key"] if edge else None
                        agent = self.nodes[c_key]["owner_agent"] if c_key else node["owner_agent"]
                        violations.append(
                            ContractViolation(
                                "BREAKING",
                                target_key,
                                c_key,
                                fname,
                                op,
                                f"Adding required field '{fname}' without a default breaks existing rows/consumers"
                                + (f" ({c_key})." if c_key else "."),
                                agent,
                            )
                        )
                else:
                    violations.append(
                        ContractViolation("SAFE", target_key, None, fname, op, f"Additive optional/defaulted field '{fname}' is backwards-compatible.", node["owner_agent"])
                    )

            elif op == "remove_field":
                if fname not in fields:
                    violations.append(
                        ContractViolation("WARNING", target_key, None, fname, op, f"Field '{fname}' does not exist on '{target_key}'.", node["owner_agent"])
                    )
                elif field_consumers:
                    for edge in field_consumers:
                        consumer = self.nodes[edge["source_node_key"]]
                        violations.append(
                            ContractViolation(
                                "BREAKING",
                                target_key,
                                consumer["node_key"],
                                fname,
                                op,
                                f"Removing '{fname}' from '{target_key}' breaks consumer '{consumer['node_key']}' ({edge['relation_type']}).",
                                consumer["owner_agent"],
                            )
                        )
                else:
                    violations.append(
                        ContractViolation("WARNING", target_key, None, fname, op, f"Removing unreferenced field '{fname}'; verify no dynamic queries depend on it.", node["owner_agent"])
                    )

            elif op == "rename_field":
                new_name = change.get("new_field_name")
                if fname not in fields:
                    violations.append(
                        ContractViolation("WARNING", target_key, None, fname, op, f"Cannot rename missing field '{fname}' on '{target_key}'.", node["owner_agent"])
                    )
                elif field_consumers:
                    for edge in field_consumers:
                        consumer = self.nodes[edge["source_node_key"]]
                        violations.append(
                            ContractViolation(
                                "BREAKING",
                                target_key,
                                consumer["node_key"],
                                fname,
                                op,
                                f"Renaming '{fname}' -> '{new_name}' breaks consumer '{consumer['node_key']}'; requires expand-contract or synchronized patch.",
                                consumer["owner_agent"],
                            )
                        )
                else:
                    violations.append(
                        ContractViolation("SAFE", target_key, None, fname, op, f"Renaming unreferenced field '{fname}' -> '{new_name}' has no direct consumer drift.", node["owner_agent"])
                    )

            elif op == "change_type":
                old_type = fields.get(fname, {}).get("type", "unknown").lower()
                new_type = str(change.get("new_type", "")).lower()
                if old_type == new_type:
                    violations.append(
                        ContractViolation("SAFE", target_key, None, fname, op, f"Type of '{fname}' is already '{new_type}'.", node["owner_agent"])
                    )
                elif (old_type, new_type) in SAFE_TYPE_WIDENINGS:
                    violations.append(
                        ContractViolation("WARNING", target_key, None, fname, op, f"Widening '{fname}' ({old_type} -> {new_type}) is backwards-compatible; verify strict serializers.", node["owner_agent"])
                    )
                else:
                    type_narrowing_count += 1
                    targets = field_consumers if field_consumers else [None]
                    for edge in targets:
                        c_key = edge["source_node_key"] if edge else None
                        agent = self.nodes[c_key]["owner_agent"] if c_key else node["owner_agent"]
                        violations.append(
                            ContractViolation(
                                "BREAKING",
                                target_key,
                                c_key,
                                fname,
                                op,
                                f"Incompatible type change on '{fname}': '{old_type}' -> '{new_type}'"
                                + (f" impacts '{c_key}'." if c_key else "."),
                                agent,
                            )
                        )

            elif op == "make_required":
                nullable_to_required += 1
                has_default = bool(change.get("default_value"))
                targets = field_consumers if field_consumers else [None]
                for edge in targets:
                    c_key = edge["source_node_key"] if edge else None
                    agent = self.nodes[c_key]["owner_agent"] if c_key else node["owner_agent"]
                    violations.append(
                        ContractViolation(
                            "WARNING" if has_default else "BREAKING",
                            target_key,
                            c_key,
                            fname,
                            op,
                            f"Tightening '{fname}' to NOT NULL on '{target_key}' "
                            + ("has backfill default; verify consumer payloads." if has_default else "will fail on existing NULL rows and unpatched consumers."),
                            agent,
                        )
                    )

            elif op == "make_optional":
                violations.append(
                    ContractViolation(
                        "SAFE" if not field_consumers else "WARNING",
                        target_key,
                        field_consumers[0]["source_node_key"] if field_consumers else None,
                        fname,
                        op,
                        f"Relaxing '{fname}' to optional requires null-guards in downstream consumers."
                        if field_consumers
                        else f"Relaxing '{fname}' to optional is safe.",
                        node["owner_agent"],
                    )
                )

        blast = self.compute_blast_radius(seed_nodes)
        affected_keys = {item["node_key"] for item in blast["affected_nodes"]}
        patch_order = self.topological_patch_order(affected_keys)
        cycles = self.detect_cycles()

        breaking_count = sum(1 for v in violations if v.severity == "BREAKING")
        warning_count = sum(1 for v in violations if v.severity == "WARNING")
        safe_count = sum(1 for v in violations if v.severity == "SAFE")

        coordinated_steps = []
        for idx, node_key in enumerate(patch_order, start=1):
            node = self.nodes[node_key]
            is_primary = node_key in set(seed_nodes)
            node_violations = [v for v in violations if v.node_key == node_key or v.consumer_node_key == node_key]
            coordinated_steps.append(
                {
                    "step": idx,
                    "node_key": node_key,
                    "layer": node["layer"],
                    "owner_agent": node["owner_agent"],
                    "action_type": "apply_primary_mutation" if is_primary else "sync_downstream_contract",
                    "blocking_issues": sum(1 for v in node_violations if v.severity == "BREAKING"),
                    "instruction": (
                        f"Apply primary contract mutation(s) to {node_key} and run migration."
                        if is_primary
                        else f"Synchronize {node_key} ({node['node_type']}) against updated upstream contract."
                    ),
                }
            )

        avg_failure = sum(self.nodes[k].get("historical_failure_rate", 0.05) for k in affected_keys) / max(1, len(affected_keys))
        max_fan_in = max((len(self.dependents.get(k, [])) for k in set(seed_nodes)), default=0)
        fk_fan_in = sum(
            1
            for k in set(seed_nodes)
            for e in self.dependents.get(k, [])
            if e["relation_type"] == "foreign_key"
        )
        layers_set = set(blast["layers_touched"])

        # 14 deterministic structural, graph-centrality, and code-coupling ML features
        ml_features = {
            "blast_radius_count": blast["blast_radius_count"],
            "breaking_changes": breaking_count,
            "warning_changes": warning_count,
            "cross_layer_hops": blast["cross_layer_hops"],
            "touches_database": 1 if "database" in layers_set else 0,
            "touches_api": 1 if "api" in layers_set else 0,
            "touches_frontend": 1 if "frontend" in layers_set else 0,
            "field_removals_or_renames": sum(
                1 for c in proposed_changes if c["operation"] in {"remove_field", "rename_field"}
            ),
            "type_changes": sum(1 for c in proposed_changes if c["operation"] == "change_type"),
            "nullable_to_required": nullable_to_required,
            "type_narrowing_count": type_narrowing_count,
            "fk_fan_in": fk_fan_in,
            "avg_node_failure_rate": round(avg_failure, 4),
            "max_fan_in": max_fan_in,
        }

        return {
            "summary": {
                "breaking_changes": breaking_count,
                "warning_changes": warning_count,
                "safe_changes": safe_count,
                "has_cycles": len(cycles) > 0,
                "cycles": cycles,
            },
            "blast_radius": blast,
            "violations": [
                {
                    "severity": v.severity,
                    "node_key": v.node_key,
                    "consumer_node_key": v.consumer_node_key,
                    "field_name": v.field_name,
                    "operation": v.operation,
                    "reason": v.reason,
                    "required_agent": v.required_agent,
                }
                for v in violations
            ],
            "topological_patch_order": patch_order,
            "coordinated_agent_steps": coordinated_steps,
            "ml_features": ml_features,
        }


def apply_changes_to_node_fields(
    current_fields: dict[str, dict[str, Any]], changes: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Pure function returning an updated node field schema after applying proposed changes."""
    updated = {k: dict(v) for k, v in current_fields.items()}
    for change in changes:
        op = change["operation"]
        fname = change["field_name"]
        if op == "add_field":
            updated[fname] = {
                "type": change.get("new_type", "string"),
                "required": bool(change.get("required", False)),
                "nullable": not bool(change.get("required", False)),
                "default": change.get("default_value"),
            }
        elif op == "remove_field":
            updated.pop(fname, None)
        elif op == "rename_field":
            new_name = change.get("new_field_name")
            if fname in updated and new_name:
                updated[new_name] = updated.pop(fname)
        elif op == "change_type":
            if fname in updated and change.get("new_type"):
                updated[fname]["type"] = change["new_type"]
        elif op == "make_required":
            if fname in updated:
                updated[fname]["required"] = True
                updated[fname]["nullable"] = False
                if change.get("default_value"):
                    updated[fname]["default"] = change["default_value"]
        elif op == "make_optional":
            if fname in updated:
                updated[fname]["required"] = False
                updated[fname]["nullable"] = True
    return updated
