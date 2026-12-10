/**
 * ContractMesh v2 Frontend Application (Zero-Build ES Module)
 */

const SAMPLE_INGEST = {
  sql: `CREATE TABLE projects (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    owner_email TEXT NOT NULL
);

CREATE TABLE tasks (
    id TEXT PRIMARY KEY NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 1,
    assignee_email TEXT
);`,
  py: `from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

class TaskResponse(BaseModel):
    id: str
    title: str
    priority: int
    assignee_email: str | None = None

@app.get("/api/tasks", response_model=TaskResponse)
def list_tasks():
    q = "SELECT id, title, priority, assignee_email FROM tasks"
    return q

@app.post("/api/tasks", response_model=TaskResponse)
def create_task(payload: TaskResponse):
    q = "INSERT INTO tasks (id, title, priority) VALUES (?, ?, ?)"
    return q`,
  ts: `export interface TaskCardProps {
  id: string;
  title: string;
  priority: number;
  assignee_email?: string;
}

export async function TaskBoard() {
  const res = await fetch("/api/tasks");
  const rows: TaskCardProps[] = await res.json();
  return rows;
}`,
};

const state = {
  apps: [],
  activeAppId: null,
  graphData: null,
  plans: [],
  selectedNodeKey: null,
  selectedPlanId: null,
  overlayPlanId: "",
  mlEval: null,
};

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function showToast(message, type = "info") {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4800);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function init() {
  document.getElementById("ing-sql").value = SAMPLE_INGEST.sql;
  document.getElementById("ing-py").value = SAMPLE_INGEST.py;
  document.getElementById("ing-ts").value = SAMPLE_INGEST.ts;
  bindTabs();
  bindControls();
  await Promise.all([loadApps(), loadMlEvaluation()]);
  runWhatIfPrediction();
}

function bindTabs() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      btn.setAttribute("aria-selected", "true");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });
}

function bindControls() {
  document.getElementById("app-select").addEventListener("change", async (e) => {
    state.activeAppId = e.target.value;
    state.selectedNodeKey = null;
    state.selectedPlanId = null;
    state.overlayPlanId = "";
    await loadActiveApp();
  });

  document.getElementById("graph-plan-overlay").addEventListener("change", (e) => {
    state.overlayPlanId = e.target.value;
    renderGraph();
  });

  document.getElementById("btn-try-demo").addEventListener("click", () => {
    document.getElementById("demo-banner").classList.remove("hidden");
    const breakingPlan = state.plans.find((p) => p.risk_tier === "HIGH" || p.risk_tier === "CRITICAL") || state.plans[0];
    if (breakingPlan) {
      state.overlayPlanId = breakingPlan.id;
      state.selectedPlanId = breakingPlan.id;
      document.getElementById("graph-plan-overlay").value = breakingPlan.id;
      renderGraph();
      renderPlansList();
      renderPlanDetail();
      showToast(`Demo active: inspecting "${breakingPlan.title}" blast radius & patches.`, "success");
    }
  });

  document.getElementById("btn-close-banner").addEventListener("click", () => {
    document.getElementById("demo-banner").classList.add("hidden");
  });

  document.getElementById("btn-reset-demo").addEventListener("click", async () => {
    try {
      await apiFetch("/api/plans/demo/reset", { method: "POST" });
      showToast("Demo database reset & re-parsed from demo_repos/.", "success");
      await loadApps();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btn-toggle-composer").addEventListener("click", () => {
    document.getElementById("composer-card").classList.toggle("hidden");
  });
  document.getElementById("btn-cancel-composer").addEventListener("click", () => {
    document.getElementById("composer-card").classList.add("hidden");
  });

  document.getElementById("preset-rename").addEventListener("click", () => {
    document.getElementById("composer-card").classList.remove("hidden");
    document.getElementById("f-title").value = "Rename amount_cents -> total_minor_units";
    document.getElementById("f-intent").value = "Standardize currency minor units across DB, API, and UI.";
    document.getElementById("f-op").value = "rename_field";
    document.getElementById("f-op").dispatchEvent(new Event("change"));
    document.getElementById("f-field").value = "amount_cents";
    document.getElementById("f-new-field").value = "total_minor_units";
    document.getElementById("f-default").value = "";
  });

  document.getElementById("preset-notnull").addEventListener("click", () => {
    document.getElementById("composer-card").classList.remove("hidden");
    document.getElementById("f-title").value = "Tighten tax_id to NOT NULL";
    document.getElementById("f-intent").value = "Require tax_id on every invoice record.";
    document.getElementById("f-op").value = "make_required";
    document.getElementById("f-op").dispatchEvent(new Event("change"));
    document.getElementById("f-field").value = "tax_id";
    document.getElementById("f-default").value = "";
  });

  document.getElementById("f-op").addEventListener("change", (e) => {
    const op = e.target.value;
    document.getElementById("wrap-new-field").classList.toggle("hidden", op !== "rename_field");
    document.getElementById("wrap-new-type").classList.toggle("hidden", !["add_field", "change_type"].includes(op));
    document.getElementById("wrap-required").classList.toggle("hidden", op !== "add_field");
  });

  document.getElementById("plan-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.graphData) return;
    const op = document.getElementById("f-op").value;
    const change = {
      target_node_key: document.getElementById("f-node").value,
      operation: op,
      field_name: document.getElementById("f-field").value.trim(),
    };
    const defVal = document.getElementById("f-default").value.trim();
    if (defVal) change.default_value = defVal;
    if (op === "rename_field") change.new_field_name = document.getElementById("f-new-field").value.trim();
    if (["add_field", "change_type"].includes(op)) change.new_type = document.getElementById("f-new-type").value.trim();
    if (op === "add_field") change.required = document.getElementById("f-required").checked;

    try {
      const res = await apiFetch("/api/plans", {
        method: "POST",
        headers: { "Idempotency-Key": `ui_${Date.now()}` },
        body: JSON.stringify({
          app_id: state.activeAppId,
          title: document.getElementById("f-title").value.trim(),
          prompt_intent: document.getElementById("f-intent").value.trim(),
          proposing_agent: document.getElementById("f-agent").value,
          base_snapshot_version: state.graphData.app.snapshot_version,
          proposed_changes: [change],
        }),
      });
      document.getElementById("composer-card").classList.add("hidden");
      document.getElementById("plan-form").reset();
      state.selectedPlanId = res.plan.id;
      state.overlayPlanId = res.plan.id;
      await loadActiveApp();
      showToast(`Analyzed & compiled patches: ${res.plan.risk_tier} risk (${(res.plan.risk_score * 100).toFixed(1)}%).`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btn-ingest-submit").addEventListener("click", async () => {
    const out = document.getElementById("ingest-result");
    try {
      const res = await apiFetch("/api/apps/ingest", {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("ing-name").value.trim(),
          description: document.getElementById("ing-desc").value.trim(),
          schema_sql: document.getElementById("ing-sql").value,
          api_py: document.getElementById("ing-py").value,
          frontend_ts: document.getElementById("ing-ts").value,
        }),
      });
      const ps = res.parse_summary;
      out.classList.remove("hidden");
      out.innerHTML = `<span class="badge badge-PASS">PARSED</span> Registered <strong>${escapeHtml(res.app.name)}</strong>: ${ps.tables_parsed} tables, ${ps.endpoints_parsed} FastAPI routes, ${ps.components_parsed} TypeScript components, and ${ps.edges_extracted} contract edges.`;
      state.activeAppId = res.app.id;
      await loadApps();
      showToast(`Parsed & registered "${res.app.name}" — view it in Tab 1!`, "success");
    } catch (err) {
      out.classList.remove("hidden");
      out.innerHTML = `<span class="badge badge-FAIL">PARSE ERROR</span> ${escapeHtml(err.message)}`;
      showToast(err.message, "error");
    }
  });

  document.getElementById("ml-sim-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await runWhatIfPrediction();
  });

  document.getElementById("btn-retrain-ml").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/ml/retrain", { method: "POST" });
      state.mlEval = res.evaluation;
      renderMlEvaluation();
      showToast(`Models retrained with ${res.evaluation.feedback_rows_incorporated} feedback event(s)!`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

async function loadApps() {
  const data = await apiFetch("/api/apps");
  state.apps = data.apps;
  const sel = document.getElementById("app-select");
  sel.innerHTML = state.apps
    .map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.name)} (v${a.snapshot_version})</option>`)
    .join("");
  if (!state.activeAppId || !state.apps.some((a) => a.id === state.activeAppId)) {
    state.activeAppId = state.apps[0]?.id || null;
  }
  sel.value = state.activeAppId;
  if (state.activeAppId) await loadActiveApp();
}

async function loadActiveApp() {
  const [graphData, plansRes] = await Promise.all([
    apiFetch(`/api/apps/${state.activeAppId}`),
    apiFetch(`/api/plans?app_id=${encodeURIComponent(state.activeAppId)}`),
  ]);
  state.graphData = graphData;
  state.plans = plansRes.plans;

  document.getElementById("snapshot-pill").textContent = `Snapshot v${graphData.app.snapshot_version}`;
  const overlaySel = document.getElementById("graph-plan-overlay");
  overlaySel.innerHTML =
    `<option value="">None (Base Graph)</option>` +
    state.plans.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.title)} [${p.risk_tier}]</option>`).join("");
  if (state.overlayPlanId && state.plans.some((p) => p.id === state.overlayPlanId)) {
    overlaySel.value = state.overlayPlanId;
  } else {
    state.overlayPlanId = "";
  }

  document.getElementById("f-node").innerHTML = graphData.nodes
    .map((n) => `<option value="${escapeHtml(n.node_key)}">${escapeHtml(n.node_key)} (${n.layer})</option>`)
    .join("");

  if (!state.selectedPlanId || !state.plans.some((p) => p.id === state.selectedPlanId)) {
    state.selectedPlanId = state.plans[0]?.id || null;
  }

  renderAppKpis();
  renderGraph();
  renderNodeInspector();
  renderPlansList();
  renderPlanDetail();
}

function renderAppKpis() {
  const { app, nodes, edges, graph_health } = state.graphData;
  const totalCredits = state.plans.reduce((acc, p) => acc + (p.estimated_credits_saved || 0), 0);
  document.getElementById("app-kpis").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">Parsed Application</div>
      <div class="kpi-value" style="font-size:1.05rem">${escapeHtml(app.name)}</div>
      <div class="kpi-sub">${escapeHtml(app.stack_summary)}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Contract Graph Topology</div>
      <div class="kpi-value">${nodes.length} Nodes / ${edges.length} Edges</div>
      <div class="kpi-sub">DB: ${graph_health.layer_counts.database} &bull; API: ${graph_health.layer_counts.api} &bull; UI: ${graph_health.layer_counts.frontend}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">DAG &amp; Concurrency Lock</div>
      <div class="kpi-value">${graph_health.is_dag ? "Acyclic (Valid)" : "Cycles Found"}</div>
      <div class="kpi-sub">Optimistic Lock: Snapshot v${app.snapshot_version}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Est. Agent Credits Saved</div>
      <div class="kpi-value">${totalCredits} Credits</div>
      <div class="kpi-sub">Across ${state.plans.length} analyzed plan(s)</div>
    </div>
  `;
}

function renderGraph() {
  const svg = document.getElementById("contract-svg");
  const { nodes, edges } = state.graphData;
  const overlayPlan = state.plans.find((p) => p.id === state.overlayPlanId);
  const blastSet = new Set((overlayPlan?.analysis?.blast_radius?.affected_nodes || []).map((n) => n.node_key));
  const patchOrder = overlayPlan?.analysis?.topological_patch_order || [];

  const columns = {
    database: { x: 145, color: "#8b5cf6", label: "DATABASE LAYER (SQL)" },
    api: { x: 460, color: "#0ea5e9", label: "BACKEND API (FASTAPI)" },
    frontend: { x: 775, color: "#10b981", label: "FRONTEND UI (TS)" },
  };
  const positions = {};
  ["database", "api", "frontend"].forEach((layer) => {
    const layerNodes = nodes.filter((n) => n.layer === layer);
    const spacing = 380 / Math.max(1, layerNodes.length);
    layerNodes.forEach((n, idx) => {
      positions[n.node_key] = { x: columns[layer].x, y: 70 + spacing * idx + spacing / 2 - 20 };
    });
  });

  let html = `
    <defs>
      <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#475d8f" />
      </marker>
      <marker id="arrow-blast" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#ef4444" />
      </marker>
    </defs>`;
  Object.values(columns).forEach((c) => {
    html += `<text x="${c.x}" y="28" text-anchor="middle" fill="#93a4cc" font-size="11" font-weight="700" letter-spacing="1">${c.label}</text>`;
  });

  edges.forEach((edge) => {
    const prov = positions[edge.target_node_key];
    const cons = positions[edge.source_node_key];
    if (!prov || !cons) return;
    const isBlast = blastSet.has(edge.target_node_key) && blastSet.has(edge.source_node_key);
    const sameCol = Math.abs(prov.x - cons.x) < 10;
    const x1 = sameCol ? prov.x : prov.x + 108;
    const y1 = sameCol ? prov.y + 48 : prov.y + 24;
    const x2 = sameCol ? cons.x : cons.x - 108;
    const y2 = sameCol ? cons.y : cons.y + 24;
    const cx = (x1 + x2) / 2;
    const pathD = sameCol ? `M ${x1} ${y1} L ${x2} ${y2}` : `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`;
    html += `<path d="${pathD}" fill="none" stroke="${isBlast ? "#ef4444" : "#3a4d78"}" stroke-width="${isBlast ? 2.5 : 1.5}" stroke-dasharray="${isBlast ? "6 3" : "none"}" marker-end="url(#${isBlast ? "arrow-blast" : "arrow"})" />`;
  });

  nodes.forEach((n) => {
    const pos = positions[n.node_key];
    const col = columns[n.layer];
    const isSelected = state.selectedNodeKey === n.node_key;
    const isBlast = blastSet.has(n.node_key);
    const stepIdx = patchOrder.indexOf(n.node_key);
    const stroke = isSelected ? "#ffffff" : isBlast ? "#ef4444" : col.color;
    html += `
      <g class="graph-node" data-key="${escapeHtml(n.node_key)}" style="cursor:pointer">
        <rect x="${pos.x - 108}" y="${pos.y}" width="216" height="48" rx="9" fill="${isBlast ? "#2a1421" : "#141d35"}" stroke="${stroke}" stroke-width="${isSelected || isBlast ? 2.4 : 1.5}" />
        <text x="${pos.x - 96}" y="${pos.y + 20}" fill="#e8eefc" font-size="11" font-weight="700" font-family="monospace">${escapeHtml(n.node_key)}</text>
        <text x="${pos.x - 96}" y="${pos.y + 37}" fill="#93a4cc" font-size="10">${escapeHtml(n.source_file || n.owner_agent)} &bull; ${Object.keys(n.fields || {}).length} fields</text>
        ${stepIdx >= 0 ? `<circle cx="${pos.x + 96}" cy="${pos.y + 12}" r="10" fill="#ef4444" /><text x="${pos.x + 96}" y="${pos.y + 16}" text-anchor="middle" fill="#fff" font-size="10" font-weight="700">${stepIdx + 1}</text>` : ""}
      </g>`;
  });

  svg.innerHTML = html;
  svg.querySelectorAll(".graph-node").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedNodeKey = el.dataset.key;
      renderGraph();
      renderNodeInspector();
    });
  });
}

function renderNodeInspector() {
  const container = document.getElementById("node-inspector");
  const node = state.graphData.nodes.find((n) => n.node_key === state.selectedNodeKey) || state.graphData.nodes[0];
  if (!node) return;
  document.getElementById("inspector-title").textContent = `Contract: ${node.node_key}`;
  const fieldsRows = Object.entries(node.fields || {})
    .map(([k, v]) => `<tr><td class="mono">${escapeHtml(k)}</td><td class="mono">${escapeHtml(v.type)}</td><td>${v.required ? "NOT NULL" : "nullable"}${v.foreign_key ? ` &bull; FK(${escapeHtml(v.foreign_key)})` : ""}</td></tr>`)
    .join("");
  const consumers = state.graphData.edges.filter((e) => e.target_node_key === node.node_key);
  container.innerHTML = `
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
      <span class="pill">${escapeHtml(node.layer)}</span>
      <span class="pill">${escapeHtml(node.owner_agent)}</span>
      <span class="pill mono">${escapeHtml(node.source_file || "manual")}</span>
    </div>
    <h3>Extracted Schema Fields</h3>
    <table class="code-table"><thead><tr><th>Field</th><th>Type</th><th>Constraints</th></tr></thead><tbody>${fieldsRows}</tbody></table>
    <h3>Downstream Consumers (${consumers.length})</h3>
    ${consumers.length ? consumers.map((e) => `<div class="step-item"><strong class="mono">${escapeHtml(e.source_node_key)}</strong> (${escapeHtml(e.relation_type)})<br/><span class="muted">Fields: ${escapeHtml((e.contract_fields || []).join(", "))}</span></div>`).join("") : `<p class="muted">Leaf node (no downstream consumers).</p>`}
  `;
}

function renderPlansList() {
  const list = document.getElementById("plans-list");
  if (!state.plans.length) {
    list.innerHTML = `<p class="muted">No change plans yet.</p>`;
    return;
  }
  list.innerHTML = state.plans
    .map((p) => {
      const dr = p.dry_run_result;
      const drBadge = dr ? `<span class="badge badge-${dr.passed ? "PASS" : "FAIL"}">Dry-Run: ${dr.passed ? "PASS" : "FAIL"}</span>` : "";
      return `
      <div class="plan-item ${p.id === state.selectedPlanId ? "selected" : ""}" data-id="${escapeHtml(p.id)}">
        <div class="plan-item-top">
          <h3>${escapeHtml(p.title)}</h3>
          <span class="badge badge-${escapeHtml(p.status)}">${escapeHtml(p.status)}</span>
        </div>
        <div class="plan-meta">
          <span class="badge badge-${escapeHtml(p.risk_tier)}">ML Risk: ${escapeHtml(p.risk_tier)} (${(p.risk_score * 100).toFixed(1)}%)</span>
          ${drBadge}
          <span>Tier: <strong class="mono">${escapeHtml(p.verification_tier)}</strong></span>
          <span>v${p.base_snapshot_version}</span>
        </div>
      </div>`;
    })
    .join("");
  list.querySelectorAll(".plan-item").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedPlanId = el.dataset.id;
      renderPlansList();
      renderPlanDetail();
    });
  });
}

function renderPlanDetail() {
  const container = document.getElementById("plan-detail");
  const plan = state.plans.find((p) => p.id === state.selectedPlanId);
  if (!plan) {
    container.innerHTML = `<p class="muted">Select a plan to view analysis, compiled patches, and dry-run controls.</p>`;
    return;
  }
  const analysis = plan.analysis;
  const pred = analysis.ml_prediction;
  const patches = plan.compiled_patches || {};
  const dr = plan.dry_run_result;

  container.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
      <strong style="font-size:1rem">${escapeHtml(plan.title)}</strong>
      <span class="badge badge-${escapeHtml(plan.status)}">${escapeHtml(plan.status)}</span>
    </div>
    <p class="muted" style="margin-top:4px">${escapeHtml(plan.prompt_intent)}</p>

    <div class="action-bar">
      <button class="btn btn-primary" id="btn-run-dry-run">Run Live SQLite Dry-Run</button>
      ${plan.status === "ANALYZED" ? `<button class="btn btn-safe" data-action="APPROVED">Approve</button>` : ""}
      ${plan.status === "APPROVED" ? `<button class="btn btn-safe" data-action="EXECUTING">Execute Atomically</button>` : ""}
      ${plan.status === "EXECUTING" ? `<button class="btn btn-safe" data-action="VERIFIED">Verify &amp; Finalize</button>` : ""}
      ${["EXECUTING", "VERIFIED"].includes(plan.status) ? `<button class="btn btn-warn" data-action="ROLLED_BACK">Rollback Snapshot</button>` : ""}
      ${["DRAFT", "ANALYZED", "APPROVED"].includes(plan.status) ? `<button class="btn btn-danger" data-action="REJECTED">Reject</button>` : ""}
      <button class="btn btn-ghost" id="btn-test-conflict">Simulate 409 Conflict</button>
    </div>

    ${
      dr
        ? `<h3>Live SQLite Dry-Run Sandbox Result</h3>
           <div class="step-item" style="border-color:${dr.passed ? "var(--safe)" : "var(--danger)"}">
             <span class="badge badge-${dr.passed ? "PASS" : "FAIL"}">${dr.passed ? "PASSED" : "FAILED"}</span>
             <strong>${dr.duration_ms}ms</strong> &bull; Seeded ${dr.rows_seeded} rows &bull; Executed ${dr.statements_executed} SQL statements
             ${dr.error ? `<div style="color:#fca5a5;margin-top:6px" class="mono">SQLite Error: ${escapeHtml(dr.error)}</div>` : ""}
             <div class="muted" style="margin-top:6px">${dr.trace.map((t) => `[${t.status.toUpperCase()}] ${escapeHtml(t.detail)}`).join("<br/>")}</div>
           </div>`
        : ""
    }

    <h3>Multi-Model ML Risk (${escapeHtml(pred.model_used)})</h3>
    <div class="step-item">
      <strong>P(Regression):</strong> ${(pred.regression_probability * 100).toFixed(1)}%
      <span class="badge badge-${escapeHtml(pred.risk_tier)}">${escapeHtml(pred.risk_tier)}</span> &bull;
      <strong>Suite:</strong> <span class="mono">${escapeHtml(pred.recommended_verification_tier)}</span> &bull;
      <strong>Savings:</strong> ${pred.estimated_credits_saved} credits
      <div class="muted" style="margin-top:5px">LR: ${(pred.model_probabilities.logistic_regression * 100).toFixed(1)}% &bull; GBDT: ${(pred.model_probabilities.gbdt_ensemble * 100).toFixed(1)}% &bull; Drivers: ${pred.top_contributors.slice(0, 3).map((c) => `${escapeHtml(c.label)} (${c.log_odds_contribution >= 0 ? "+" : ""}${c.log_odds_contribution.toFixed(2)})`).join(", ")}</div>
    </div>

    <h3>Compiled SQL Migration &amp; Code Patch Diffs</h3>
    <div class="muted">SQL Up Migration:</div>
    <pre class="code-block">${escapeHtml((patches.sql_migration_up || []).join("\n"))}</pre>
    <div class="muted">Backend FastAPI/Pydantic Diff:</div>
    <pre class="code-block">${escapeHtml(patches.backend_unified_diff || "")}</pre>
    <div class="muted">Frontend TypeScript Diff:</div>
    <pre class="code-block">${escapeHtml(patches.frontend_unified_diff || "")}</pre>

    <h3>Deterministic Violations (${analysis.violations.length}) &amp; Topological Order</h3>
    ${analysis.violations.map((v) => `<div class="violation-item"><span class="badge badge-${escapeHtml(v.severity)}">${escapeHtml(v.severity)}</span> <strong class="mono">${escapeHtml(v.node_key)}.${escapeHtml(v.field_name)}</strong> ${v.consumer_node_key ? `&rarr; <span class="mono">${escapeHtml(v.consumer_node_key)}</span>` : ""}<div class="muted">${escapeHtml(v.reason)}</div></div>`).join("")}

    <h3>Audit Trail</h3>
    ${(plan.audit_logs || []).map((l) => `<div class="audit-item"><strong>${escapeHtml(l.from_status || "START")} &rarr; ${escapeHtml(l.to_status)}</strong> <span class="muted">(${escapeHtml(l.actor)})</span><div class="muted">${escapeHtml(l.note)}</div></div>`).join("")}
  `;

  document.getElementById("btn-run-dry-run")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch(`/api/plans/${plan.id}/dry-run`, { method: "POST" });
      await loadActiveApp();
      const passed = res.dry_run_result.passed;
      showToast(passed ? "SQLite Dry-Run PASSED cleanly!" : `SQLite Dry-Run FAILED: ${res.dry_run_result.error}`, passed ? "success" : "error");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  container.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/plans/${plan.id}/transition`, {
          method: "POST",
          body: JSON.stringify({
            target_status: btn.dataset.action,
            actor: "evaluator_ui",
            expected_snapshot_version: state.graphData.app.snapshot_version,
          }),
        });
        showToast(`Transitioned to ${btn.dataset.action}.`, "success");
        await loadApps();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  document.getElementById("btn-test-conflict")?.addEventListener("click", async () => {
    try {
      await apiFetch("/api/plans", {
        method: "POST",
        body: JSON.stringify({
          app_id: state.activeAppId,
          title: "Simulated Stale Concurrent Agent Edit",
          prompt_intent: "Simulating parallel agent targeting an outdated snapshot.",
          proposing_agent: "frontend_agent",
          base_snapshot_version: state.graphData.app.snapshot_version + 99,
          proposed_changes: [{ target_node_key: state.graphData.nodes[0].node_key, operation: "add_field", field_name: "stale_probe", new_type: "string", required: false }],
        }),
      });
    } catch (err) {
      showToast(`Optimistic Lock Verified (HTTP ${err.status}): ${err.message}`, "success");
    }
  });
}

async function loadMlEvaluation() {
  const res = await apiFetch("/api/ml/evaluation");
  state.mlEval = res.evaluation;
  renderMlEvaluation();
}

function renderMlEvaluation() {
  const ev = state.mlEval;
  const prod = ev.production_metrics;
  const heur = ev.models.heuristic_baseline.metrics;

  document.getElementById("ml-kpis").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">Selected Production Model</div>
      <div class="kpi-value" style="font-size:1.05rem">${escapeHtml(ev.selected_production_model)}</div>
      <div class="kpi-sub">Auto-selected via 5-fold CV ROC-AUC</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Production ROC-AUC</div>
      <div class="kpi-value">${prod.roc_auc.toFixed(4)}</div>
      <div class="kpi-sub">+${(ev.auc_lift_over_baseline * 100).toFixed(1)}% over rule baseline (${heur.roc_auc.toFixed(4)})</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Calibration (Brier Score)</div>
      <div class="kpi-value">${prod.brier_score.toFixed(4)}</div>
      <div class="kpi-sub">Baseline: ${heur.brier_score.toFixed(4)} (lower is better)</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Training + Feedback Rows</div>
      <div class="kpi-value">${ev.dataset_size} Runs</div>
      <div class="kpi-sub">${ev.feedback_rows_incorporated} live feedback event(s) merged</div>
    </div>
  `;

  const rowsHtml = Object.entries(ev.models)
    .map(([key, item]) => {
      const m = item.metrics;
      const isSel = key === ev.selected_production_model;
      return `<tr>
        <td><strong>${escapeHtml(item.label)}</strong> ${isSel ? `<span class="badge badge-PASS">PROD</span>` : ""}</td>
        <td class="mono">${m.roc_auc.toFixed(4)}</td>
        <td class="mono">${m.f1.toFixed(4)}</td>
        <td class="mono">${m.brier_score.toFixed(4)}</td>
        <td class="mono">${m.inference_latency_ms.toFixed(3)}ms</td>
      </tr>`;
    })
    .join("");
  document.getElementById("ml-comparison-table").innerHTML = `
    <table class="code-table">
      <thead><tr><th>Model (5-Fold Stratified CV)</th><th>ROC-AUC</th><th>F1</th><th>Brier</th><th>Latency</th></tr></thead>
      <tbody>${rowsHtml}</tbody>
    </table>`;

  const maxAbs = Math.max(...ev.feature_importance.map((f) => Math.abs(f.standardized_weight)), 0.01);
  document.getElementById("ml-feature-bars").innerHTML = ev.feature_importance
    .slice(0, 9)
    .map((f) => {
      const pct = Math.min(100, (Math.abs(f.standardized_weight) / maxAbs) * 100);
      return `<div class="bar-row"><span>${escapeHtml(f.label)}</span><div class="bar-track"><div class="bar-fill ${f.standardized_weight < 0 ? "neg" : ""}" style="width:${pct.toFixed(1)}%"></div></div><span class="mono">${f.standardized_weight >= 0 ? "+" : ""}${f.standardized_weight.toFixed(2)}</span></div>`;
    })
    .join("");
}

async function runWhatIfPrediction() {
  const payload = {
    blast_radius_count: Number(document.getElementById("sim-blast").value),
    breaking_changes: Number(document.getElementById("sim-breaking").value),
    cross_layer_hops: Number(document.getElementById("sim-hops").value),
    max_fan_in: Number(document.getElementById("sim-fanin").value),
    field_removals_or_renames: Number(document.getElementById("sim-rem").value),
    nullable_to_required: Number(document.getElementById("sim-notnull").value),
    fk_fan_in: Number(document.getElementById("sim-fk").value),
    avg_node_failure_rate: Number(document.getElementById("sim-fail").value),
    touches_database: document.getElementById("sim-db").checked,
    touches_api: true,
    touches_frontend: document.getElementById("sim-ui").checked,
  };
  try {
    const res = await apiFetch("/api/ml/predict", { method: "POST", body: JSON.stringify(payload) });
    const p = res.prediction;
    document.getElementById("ml-sim-result").innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <div><strong>P(Regression):</strong> <span class="mono" style="font-size:1.15rem">${(p.regression_probability * 100).toFixed(1)}%</span></div>
        <span class="badge badge-${escapeHtml(p.risk_tier)}">${escapeHtml(p.risk_tier)} RISK</span>
      </div>
      <div class="muted" style="margin-top:8px">
        Suite: <strong class="mono">${escapeHtml(p.recommended_verification_tier)}</strong> &bull;
        LR: ${(p.model_probabilities.logistic_regression * 100).toFixed(1)}% &bull;
        GBDT: ${(p.model_probabilities.gbdt_ensemble * 100).toFixed(1)}% &bull;
        Savings: <strong>${p.estimated_credits_saved} credits</strong>
      </div>
      <div class="muted" style="margin-top:8px">Top Drivers: ${p.top_contributors.slice(0, 4).map((c) => `${escapeHtml(c.label)} (${c.log_odds_contribution >= 0 ? "+" : ""}${c.log_odds_contribution.toFixed(2)})`).join(" &bull; ")}</div>
    `;
  } catch (err) {
    showToast(err.message, "error");
  }
}

init();
