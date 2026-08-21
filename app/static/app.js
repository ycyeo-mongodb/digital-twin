/* Leafy Digital Twin — front-end glue.
 *
 * Wires the 3D scene to the REST API, the SSE live stream, and the chat panel.
 * Default side-panel state is a Risk Inbox; selecting an asset replaces it.
 */

import { ShopFloorScene } from "./three-scene.js";

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------
const sceneEl = document.getElementById("three-canvas");
const scene = new ShopFloorScene(sceneEl);

const state = {
  twins: new Map(),       // id -> twin doc
  events: [],
  selectedId: null,
  sessionId: null,
  simRunning: false,
  recentCriticalAlerts: new Map(), // assetId -> last triggered ms
  memoryLog: [],          // sequential per-turn memory traces, rendered in the Agent Memory tab
  memoryTurnSeq: 0,
};

const apiUrl = (path = "") => path ? `api/${path}` : "api";

const ALERT_COOLDOWN_MS = 90_000; // don't auto-fire chat for the same asset more than this

sceneEl.addEventListener("twin-selected", (e) => openTwin(e.detail.id));
document.getElementById("panel-close").addEventListener("click", () => closeTwin());

document.getElementById("chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const inp = document.getElementById("chat-input");
  const q = inp.value.trim();
  if (q) sendChat(q);
  inp.value = "";
});

for (const chip of document.querySelectorAll(".chat-suggestions .chip")) {
  chip.addEventListener("click", () => sendChat(chip.dataset.q));
}

// Chat expand / collapse — half-screen overlay
document.getElementById("chat-expand-btn").addEventListener("click", () => {
  const w = document.getElementById("chat-wrap");
  w.classList.toggle("expanded");
  const log = document.getElementById("chat-log");
  log.scrollTop = log.scrollHeight;
});
// Escape collapses the expanded chat
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const w = document.getElementById("chat-wrap");
    if (w && w.classList.contains("expanded")) w.classList.remove("expanded");
  }
});

document.getElementById("sim-toggle").addEventListener("click", toggleSim);

// ---------------------------------------------------------------------------
// Initial load
// ---------------------------------------------------------------------------
async function bootstrap() {
  try {
    await Promise.all([loadTwins(), loadDashboard(), refreshSimStatus()]);
    renderRiskInbox();
    connectStream();
    setInterval(refreshSimStatus, 1000);
  } catch (e) {
    console.error("bootstrap failed", e);
    setStreamStatus("err", "API error");
    document.getElementById("panel-body").innerHTML =
      `<div class="inbox-empty">API error.</div>`;
  }
}

async function loadTwins() {
  const r = await fetch(apiUrl("twins"));
  const data = await r.json();
  for (const t of data.items) state.twins.set(t._id, t);
  scene.setTwins(data.items);
}

async function loadDashboard() {
  const r = await fetch(apiUrl("dashboard"));
  const d = await r.json();
  document.getElementById("kpi-assets").textContent = d.assets ?? "—";
  document.getElementById("kpi-critical").textContent = (d.byRisk?.critical) ?? 0;
  document.getElementById("kpi-high").textContent = (d.byRisk?.high) ?? 0;
  document.getElementById("kpi-events").textContent = d.openEvents ?? 0;
}

function formatCompact(n) {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(0) + "k";
  return String(n);
}

// ---------------------------------------------------------------------------
// Simulator control + status
// ---------------------------------------------------------------------------
async function toggleSim() {
  const btn = document.getElementById("sim-toggle");
  btn.disabled = true;
  try {
    if (state.simRunning) {
      await fetch(apiUrl("sim/stop"), { method: "POST" });
    } else {
      await fetch(apiUrl("sim/start"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ intervalMs: 1.0 }),
      });
      // Reset alert cooldowns when restarting a session.
      state.recentCriticalAlerts.clear();
    }
  } catch (e) {
    console.error("sim toggle failed", e);
  } finally {
    btn.disabled = false;
    refreshSimStatus();
  }
}

async function refreshSimStatus() {
  try {
    const r = await fetch(apiUrl("sim/status"));
    const s = await r.json();
    const wasRunning = state.simRunning;
    state.simRunning = !!s.running;
    renderSimHud(s);
    if (state.simRunning && !wasRunning) {
      const assets = s.assetCount || state.twins.size || 0;
      const assetTxt = assets > 0 ? `<strong>${assets}</strong> digital twins` : "the plant";
      pushChatBubble("bot",
        `Plant is running normally. Streaming ${assetTxt} at <strong>${s.intervalMs} ms</strong> per tick ` +
        `into the <code>telemetry_ts</code> time-series collection on MongoDB Atlas. ` +
        `Twin state, risk score, and events are re-derived every 400 ms — I'll flag any twin the moment it crosses a threshold.`
      );
    }
    if (!state.simRunning && wasRunning) {
      pushChatBubble("bot", `Simulation stopped · <strong>${(s.writesTotal || 0).toLocaleString()}</strong> total writes to Atlas time-series. Twins reset to healthy baseline.`);
    }
  } catch (e) {
    // ignore polling errors
  }
}

function renderSimHud(s) {
  const titleEl = document.getElementById("sim-title");
  const btnEl = document.getElementById("sim-toggle");
  const intervalEl = document.getElementById("sim-interval");
  const writesEl = document.getElementById("sim-writes");
  const rateEl = document.getElementById("sim-rate");
  const elapsedEl = document.getElementById("sim-elapsed");
  const kpiRate = document.getElementById("kpi-rate");

  intervalEl.textContent = s.intervalMs;
  writesEl.textContent = (s.writesTotal ?? 0).toLocaleString();
  rateEl.textContent = Math.round(s.writesPerSec ?? 0).toLocaleString();
  elapsedEl.textContent = Math.round(s.elapsedSec ?? 0);
  if (kpiRate) {
    kpiRate.textContent = Math.round(s.writesPerSec ?? 0).toLocaleString();
    kpiRate.classList.toggle("live", !!s.running && (s.writesPerSec ?? 0) > 0);
  }

  if (s.running) {
    titleEl.textContent = "Streaming";
    titleEl.classList.add("running");
    btnEl.textContent = "Stop simulation";
    btnEl.classList.add("running");
  } else {
    titleEl.textContent = "Idle";
    titleEl.classList.remove("running");
    btnEl.textContent = "Start simulation";
    btnEl.classList.remove("running");
  }
}

// ---------------------------------------------------------------------------
// SSE — live updates
// ---------------------------------------------------------------------------
function setStreamStatus(kind, text) {
  const dot = document.getElementById("sse-dot");
  dot.className = "dot " + (kind === "live" ? "live" : kind === "err" ? "err" : "");
  document.getElementById("sse-text").textContent = text;
}

function connectStream() {
  setStreamStatus("", "connecting…");
  const es = new EventSource(apiUrl("stream"));
  es.addEventListener("hello", () => setStreamStatus("live", "live"));
  es.addEventListener("ping", () => {});
  es.addEventListener("change", (m) => {
    try { handleChange(JSON.parse(m.data)); } catch (e) { console.error(e); }
  });
  es.onerror = () => {
    setStreamStatus("err", "reconnecting…");
    setTimeout(() => { es.close(); connectStream(); }, 4000);
  };
}

function handleChange(payload) {
  if (!payload?.doc) return;
  if (payload.kind === "twins") {
    state.twins.set(payload.doc._id, payload.doc);
    scene.updateTwin(payload.doc);
    if (state.selectedId === payload.doc._id) renderTwinPanel(payload.doc);
    else renderRiskInboxDebounced();
    refreshKpisDebounced();
  } else if (payload.kind === "events") {
    state.events.unshift(payload.doc);
    if (state.selectedId === payload.doc.assetId) openTwin(state.selectedId, { skipScene: true });
    refreshKpisDebounced();
    maybeAutoAlert(payload.doc);
    maybeShowAIToast(payload.doc);
  }
}

// ---------------------------------------------------------------------------
// AI-created work-order toast — fires when the agent autonomously opens a WO.
// ---------------------------------------------------------------------------
function maybeShowAIToast(ev) {
  if (!ev || ev.kind !== "ai_action_work_order") return;
  const woId = ev.linkedWorkOrder;
  if (!woId) return;
  showAIToast(woId, ev.assetId, ev.summary);
}

async function showAIToast(woId, assetId, summary) {
  let wo = null;
  try {
    const r = await fetch(apiUrl(`work-orders?assetId=${encodeURIComponent(assetId)}`));
    if (r.ok) {
      const d = await r.json();
      wo = (d.items || []).find(w => w._id === woId) || null;
    }
  } catch (e) { /* ignore */ }

  const container = document.getElementById("ai-toast-container");
  const el = document.createElement("div");
  el.className = "ai-toast";
  el.dataset.woId = woId;
  const severity = (wo?.severity || "critical").toUpperCase();
  const action = wo?.action || "maintenance action";
  const part = wo?.parts?.[0]?.sku ? ` · part <code>${wo.parts[0].sku}</code>` : "";
  const downtime = wo?.estDowntimeMin ? ` · ${wo.estDowntimeMin} min downtime` : "";
  const cited = (wo?.citedManuals || []).slice(0, 2).map(c => `<code>${escapeHtml(c)}</code>`).join(" · ");
  const reasoning = wo?.aiReasoning ? `<div class="ai-toast-body" style="margin-top:6px;font-style:italic">${escapeHtml(wo.aiReasoning.slice(0, 260))}${wo.aiReasoning.length > 260 ? "…" : ""}</div>` : "";
  el.innerHTML = `
    <div class="ai-toast-head"><span class="ai-toast-dot"></span>🤖 AI COPILOT · WORK ORDER CREATED · ${severity}</div>
    <div class="ai-toast-title">${escapeHtml(assetId)} — <code>${escapeHtml(woId)}</code></div>
    <div class="ai-toast-body"><code>${escapeHtml(action)}</code>${part}${downtime}</div>
    ${cited ? `<div class="ai-toast-body" style="margin-top:4px;">Cited: ${cited}</div>` : ""}
    ${reasoning}
    <div class="ai-toast-actions">
      <button class="ai-toast-btn" data-ack="${escapeHtml(woId)}">Acknowledge &amp; Start</button>
      <button class="ai-toast-btn ghost" data-view="${escapeHtml(assetId)}">View twin</button>
      <button class="ai-toast-btn ghost" data-dismiss>Dismiss</button>
    </div>
  `;
  container.appendChild(el);

  el.querySelector("[data-dismiss]").addEventListener("click", (e) => {
    e.stopPropagation();
    el.remove();
  });
  el.querySelector("[data-view]").addEventListener("click", (e) => {
    e.stopPropagation();
    openTwin(assetId);
    el.remove();
  });
  el.querySelector("[data-ack]").addEventListener("click", async (e) => {
    e.stopPropagation();
    try {
      const r = await fetch(apiUrl(`work-orders/${encodeURIComponent(woId)}/acknowledge`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ technician: "tech.on-shift" }),
      });
      if (r.ok) {
        pushChatBubble("bot", `Technician acknowledged <code>${woId}</code> — work in progress.`);
      }
    } catch {}
    el.remove();
  });

  // Auto-dismiss after 45s if the user doesn't act.
  setTimeout(() => { if (document.body.contains(el)) el.remove(); }, 45000);
}

// ---------------------------------------------------------------------------
// Auto-alert: when a critical predicted_failure / fault event arrives,
// announce it in the chat panel and immediately ask Bedrock about it.
// ---------------------------------------------------------------------------
function maybeAutoAlert(ev) {
  if (!ev || !ev.assetId) return;
  const severity = (ev.severity || "").toLowerCase();
  const kind = (ev.kind || "").toLowerCase();
  if (severity !== "critical" && kind !== "fault") return;
  if (!["predicted_failure", "fault"].includes(kind)) return;

  const now = Date.now();
  const last = state.recentCriticalAlerts.get(ev.assetId) || 0;
  if (now - last < ALERT_COOLDOWN_MS) return;
  state.recentCriticalAlerts.set(ev.assetId, now);

  pushSystemBubble(ev.assetId, ev.summary || "");
  // Small delay so the user sees the alert appear before Claude's answer streams in.
  setTimeout(() => {
    sendChat(
      `${ev.assetId} just crossed critical risk (${ev.summary || "predicted failure"}). ` +
      `What's the root cause and what should we do right now?`,
      { auto: true }
    );
  }, 700);
}

function pushSystemBubble(assetId, summary) {
  const log = document.getElementById("chat-log");
  const b = document.createElement("div");
  b.className = "chat-bubble system";
  b.innerHTML = `
    <span class="alert-dot"></span>
    <span><strong>${escapeHtml(assetId)}</strong> has a problem — invoking <code>Amazon Bedrock</code>…
    <br/><span class="muted small">${escapeHtml(summary)}</span></span>
  `;
  log.appendChild(b);
  log.scrollTop = log.scrollHeight;
}

let _kpiTimer = null;
function refreshKpisDebounced() {
  if (_kpiTimer) clearTimeout(_kpiTimer);
  _kpiTimer = setTimeout(loadDashboard, 600);
}

let _inboxTimer = null;
function renderRiskInboxDebounced() {
  if (state.selectedId) return;
  if (_inboxTimer) clearTimeout(_inboxTimer);
  _inboxTimer = setTimeout(renderRiskInbox, 400);
}

// ---------------------------------------------------------------------------
// Side panel — default "Risk Inbox" state
// ---------------------------------------------------------------------------
function renderRiskInbox() {
  document.getElementById("panel-eyebrow").textContent = "Risk inbox";
  document.getElementById("panel-title").textContent = "Top at-risk assets";
  document.getElementById("panel-sub").textContent = "Updated live · MongoDB Atlas Change Streams";
  document.getElementById("panel-close").style.display = "none";

  const rows = [...state.twins.values()]
    .map((t) => ({
      id: t._id,
      type: t.type,
      line: t.line,
      score: (t.predictedRisk || {}).score ?? 0,
      label: (t.predictedRisk || {}).label ?? "low",
      factor: (t.predictedRisk || {}).topFactor ?? "—",
      action: (t.recommendedAction || {}).action ?? "",
    }))
    .sort((a, b) => b.score - a.score);

  const body = document.getElementById("panel-body");
  if (rows.length === 0) {
    body.innerHTML = `<div class="inbox-empty">No twins yet. Start the simulator.</div>`;
    return;
  }

  body.innerHTML = `
    <div class="section">
      <h4>Ranked by predicted risk</h4>
      ${rows.map(r => `
        <div class="inbox-row" data-id="${r.id}">
          <span class="inbox-bullet ${r.label}"></span>
          <div class="inbox-mid">
            <div class="inbox-id">${r.id} <span class="muted small">· ${prettyType(r.type)}</span></div>
            <div class="inbox-meta">${r.line} · ${humanize(r.factor)}</div>
          </div>
          <div class="inbox-risk ${r.label}">${Math.round(r.score * 100)}%</div>
        </div>
      `).join("")}
    </div>
  `;
  for (const el of body.querySelectorAll(".inbox-row")) {
    el.addEventListener("click", () => openTwin(el.dataset.id));
  }
}

// ---------------------------------------------------------------------------
// Side panel — twin detail
// ---------------------------------------------------------------------------
async function openTwin(id, opts = {}) {
  state.selectedId = id;
  if (!opts.skipScene) scene.focusOn(id);

  document.getElementById("panel-close").style.display = "";

  const r = await fetch(apiUrl(`twins/${encodeURIComponent(id)}`));
  if (!r.ok) {
    document.getElementById("panel-title").textContent = id;
    document.getElementById("panel-body").innerHTML = `<div class="inbox-empty">Twin not found.</div>`;
    return;
  }
  const data = await r.json();
  renderTwinPanel(data.twin, data.telemetry, data.events);
}

function closeTwin() {
  state.selectedId = null;
  scene.clearSelection();
  renderRiskInbox();
}

function renderTwinPanel(twin, telemetry, twinEvents) {
  document.getElementById("panel-eyebrow").textContent = prettyType(twin.type);
  document.getElementById("panel-title").textContent = twin._id;
  document.getElementById("panel-sub").textContent = `${twin.line || ""} · ${twin.station || ""}`;

  const cs = twin.currentState || {};
  const metrics = cs.metrics || {};
  const pr = twin.predictedRisk || {};
  const ra = twin.recommendedAction;

  const metricTiles = Object.entries(metrics)
    .filter(([_, v]) => v !== null && v !== undefined)
    .map(([k, v]) => `
      <div class="metric-tile">
        <div class="m-key">${humanize(k)}</div>
        <div class="m-val">${formatMetric(v)}</div>
      </div>
    `).join("");

  const sparkSvg = telemetry && telemetry.length ? buildSparkline(telemetry) : "";

  const window_ = pr.predictedFailureWindow
    ? `${pr.predictedFailureWindow.hoursMin}–${pr.predictedFailureWindow.hoursMax} h`
    : "—";
  const riskBlock = `
    <div class="section">
      <h4>Predicted risk
        <span class="info-pop-anchor">
          <button class="info-btn" data-info-btn>?</button>
          <div class="info-pop" data-info-pop>
            <strong>Predicted risk</strong> is the twin's likelihood-of-failure score (0–1) computed from live telemetry.<br/><br/>
            In this demo it's a rule-based score (see <code>risk_scorer.py</code>); in production it's typically a per-asset ML model on SageMaker or Bedrock. The contract is identical — write the score back onto the twin document.
            <table>
              <tr><td class="dot"><span class="swatch swatch-critical"></span></td><td><strong>≥ 0.85</strong> critical — act now</td></tr>
              <tr><td class="dot"><span class="swatch swatch-high"></span></td><td><strong>0.65–0.84</strong> high</td></tr>
              <tr><td class="dot"><span class="swatch swatch-medium"></span></td><td><strong>0.40–0.64</strong> medium</td></tr>
              <tr><td class="dot"><span class="swatch swatch-low"></span></td><td><strong>&lt; 0.40</strong> low</td></tr>
            </table>
          </div>
        </span>
      </h4>
      <div class="risk-row">
        <div class="risk-score">${Math.round((pr.score || 0) * 100)}<small>%</small></div>
        <div class="risk-label ${pr.label || "low"}">${pr.label || "low"}</div>
      </div>
      <div class="risk-detail">
        Top factor: <code>${pr.topFactor || "—"}</code><br/>
        Failure window: ${window_}
      </div>
    </div>
  `;

  const actionBlock = ra ? `
    <div class="section">
      <h4>Recommended action</h4>
      <div class="action-card">
        <div class="action-title">${humanize(ra.action)}</div>
        <div class="action-meta">
          ${ra.partNumber ? `Part <code>${ra.partNumber}</code> · ` : ""}
          ${ra.estDowntimeMin ?? 0} min downtime · confidence ${Math.round((ra.confidence ?? 0) * 100)}%
        </div>
        <div class="action-evidence">
          Evidence: ${(ra.evidence || []).map(e => `<code>${e.id}${e.section ? " §" + e.section : ""}</code>`).join(" ") || "—"}
        </div>
        <div class="action-buttons">
          <button class="btn btn-primary" data-action="open-wo">Open work order</button>
          <button class="btn" data-action="ask">Ask copilot</button>
        </div>
      </div>
    </div>
  ` : "";

  const eventList = (twinEvents || []).slice(0, 5).map(e => `
    <div class="evt-row">
      <div>
        <strong>${humanize(e.kind || "")}</strong> <span class="muted small">${e._id || ""}</span>
        <div class="muted small">${e.summary || ""}</div>
      </div>
      <span class="evt-sev ${e.severity || "low"}">${e.severity || ""}</span>
    </div>
  `).join("") || `<div class="muted small">No recent events.</div>`;

  document.getElementById("panel-body").innerHTML = `
    <div class="section">
      <h4>Live metrics</h4>
      <div class="metrics-grid">${metricTiles}</div>
      ${sparkSvg}
    </div>
    ${riskBlock}
    ${actionBlock}
    <div class="section">
      <h4>Recent events</h4>
      ${eventList}
    </div>
  `;

  const openWoBtn = document.querySelector('[data-action="open-wo"]');
  if (openWoBtn) openWoBtn.addEventListener("click", () => confirmAndCreateWorkOrder(twin));
  const askBtn = document.querySelector('[data-action="ask"]');
  if (askBtn) askBtn.addEventListener("click", () => sendChat(`Why is ${twin._id} at risk and what should we do now?`));
}

function prettyType(t) {
  return String(t || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
function humanize(s) { return String(s || "").replace(/_/g, " "); }
function formatMetric(v) {
  if (typeof v === "number") return Number.isInteger(v) ? v : v.toFixed(2);
  if (v === null || v === undefined) return "—";
  return String(v);
}

function buildSparkline(telemetry) {
  const firstSample = telemetry.find(t => t && t.metrics);
  if (!firstSample) return "";
  let chosen = null;
  for (const [k, v] of Object.entries(firstSample.metrics)) {
    if (typeof v === "number") { chosen = k; break; }
  }
  if (!chosen) return "";
  const points = telemetry
    .map(t => t.metrics?.[chosen])
    .filter(v => typeof v === "number");
  if (points.length < 2) return "";
  const min = Math.min(...points), max = Math.max(...points);
  const w = 280, h = 50, pad = 2;
  const range = (max - min) || 1;
  const d = points.map((v, i) => {
    const x = pad + (i / (points.length - 1)) * (w - 2 * pad);
    const y = h - pad - ((v - min) / range) * (h - 2 * pad);
    return (i === 0 ? "M" : "L") + x.toFixed(1) + " " + y.toFixed(1);
  }).join(" ");
  // gradient fill under curve
  const area = d + ` L ${w - pad} ${h - pad} L ${pad} ${h - pad} Z`;
  return `
    <svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
      <defs>
        <linearGradient id="sg" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%"  stop-color="#00ed64" stop-opacity="0.45"/>
          <stop offset="100%" stop-color="#00ed64" stop-opacity="0"/>
        </linearGradient>
      </defs>
      <path d="${area}" fill="url(#sg)"/>
      <path d="${d}" fill="none" stroke="#00ed64" stroke-width="1.6"/>
    </svg>
    <div class="spark-cap">${humanize(chosen)} · last ${points.length} samples</div>
  `;
}

async function confirmAndCreateWorkOrder(twin) {
  if (!twin.recommendedAction) return;
  const ra = twin.recommendedAction;
  const ok = confirm(`Open work order on ${twin._id}?\n\nAction: ${ra.action}\nPart: ${ra.partNumber || "—"}\nDowntime: ~${ra.estDowntimeMin}m`);
  if (!ok) return;
  const r = await fetch(apiUrl("work-orders"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      assetId: twin._id,
      action: ra.action,
      partNumber: ra.partNumber,
      estDowntimeMin: ra.estDowntimeMin,
      scheduledFor: ra.suggestedWindow,
      notes: `Created from twin panel for ${twin._id}.`,
      confirmed: true,
    }),
  });
  if (r.ok) {
    const data = await r.json();
    pushChatBubble("bot", `Work order <code>${data.workOrder._id}</code> created for ${twin._id}.`);
  } else {
    pushChatBubble("bot", `Work order creation failed: ${await r.text()}`);
  }
}

// ---------------------------------------------------------------------------
// Chat
// ---------------------------------------------------------------------------
async function sendChat(prompt, opts = {}) {
  if (!opts.auto) pushChatBubble("user", prompt);
  const log = document.getElementById("chat-log");
  const pending = document.createElement("div");
  pending.className = "chat-bubble bot";
  pending.innerHTML = `<span class="spinner"></span>${opts.auto ? "Asking Claude Sonnet 4.5…" : "thinking…"}`;
  log.appendChild(pending);
  log.scrollTop = log.scrollHeight;

  document.getElementById("chat-send").disabled = true;
  try {
    const r = await fetch(apiUrl("chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, sessionId: state.sessionId }),
    });
    if (!r.ok) throw new Error(await r.text());
    const data = await r.json();
    state.sessionId = data.sessionId;
    pending.remove();
    const turnId = recordMemoryTurn(prompt, data.memoryUsage);
    pushChatBubble("bot", renderAnswer(data, turnId));
  } catch (e) {
    pending.innerHTML = `Sorry — chat error: ${escapeHtml(String(e))}`;
  } finally {
    document.getElementById("chat-send").disabled = false;
  }
}

function pushChatBubble(role, html) {
  const log = document.getElementById("chat-log");
  const b = document.createElement("div");
  b.className = "chat-bubble " + role;
  if (role === "user") b.textContent = html;
  else b.innerHTML = html;
  log.appendChild(b);
  log.scrollTop = log.scrollHeight;
}

// The system prompt instructs the model to append its own trailing
// "_Tools used: a → b → c_" trace (optionally preceded by a "---" rule) to
// every answer. We already render a clean Tools/Citations line from the
// structured data.tools / data.citations — so the model's inline copy is a
// redundant, inconsistently-formatted leftover. Strip it before rendering.
function stripInlineToolsTrace(md) {
  if (!md) return md;
  return md
    .replace(/\n{0,2}-{3,}\s*\n+\s*_?Tools used:[\s\S]*$/i, "")
    .replace(/\n{0,2}_?Tools used:[\s\S]*$/i, "")
    .trimEnd();
}

function renderAnswer(data, turnId) {
  const md = mdToHtml(stripInlineToolsTrace(data.answer || ""));
  const tools = (data.tools || []).map(t => `<code>${t.name}</code>`).join(" ");
  const cit = (data.citations || []).slice(0, 5)
    .map(c => `<code>${c.id}${c.section ? " §" + c.section : ""}</code>`).join(" ");
  return `
    ${md}
    ${(tools || cit) ? `<div class="chat-tools">
      ${tools ? `Tools: ${tools}` : ""}
      ${cit ? `<br/>Citations: ${cit}` : ""}
    </div>` : ""}
    ${renderMemoryMini(data.memoryUsage, turnId)}
  `;
}

// ---------------------------------------------------------------------------
// Memory usage rendering
//
//   Chat bubbles show only a single, minimal summary line (kept deliberately
//   unobtrusive so the conversation stays easy to follow). The full per-tier
//   breakdown is rendered as a sequential, numbered list per turn in the
//   "Agent Memory" tab of the MongoDB Live Query Monitor — see
//   buildMemorySteps / renderAgentMemoryTab below.
// ---------------------------------------------------------------------------

const TIER_META = {
  cache:      { label: "Semantic cache",     tierLabel: "short-term" },
  session:    { label: "Session memory",     tierLabel: "short-term" },
  working:    { label: "Working memory",     tierLabel: "short-term" },
  episodic:   { label: "Episodic memory",    tierLabel: "long-term" },
  procedural: { label: "Procedural memory",  tierLabel: "long-term" },
  shift:      { label: "Shift blackboard",   tierLabel: "short-term shared" },
  team:       { label: "Team memory",        tierLabel: "long-term shared" },
  extractor:  { label: "LT memory extractor", tierLabel: "async" },
};

// Build an ordered list of { tier, cls, summary, detail } steps from one
// turn's memoryUsage payload. Order mirrors the real lookup sequence
// (cache -> session -> working -> episodic -> procedural -> shift -> team -> extractor).
function buildMemorySteps(mu) {
  if (!mu) return [];
  const steps = [];

  const cache = mu.cache || {};
  if (cache.hit) {
    steps.push({
      tier: "cache", cls: "cache",
      summary: `HIT · similarity ${(cache.topScore || 0).toFixed(2)} — Bedrock skipped`,
      detail: `
        <div class="mem-item"><span class="mem-name">$vectorSearch</span> on <span class="mono">semantic_cache</span>
          matched at <span class="mono">${(cache.topScore || 0).toFixed(4)}</span> (threshold 0.95).</div>
        <div class="mem-item"><span class="muted">cache id:</span> <span class="mono">${escapeHtml(cache.cacheId || "—")}</span></div>
        <div class="mem-item"><span class="muted">checked in:</span> ${cache.checkedInMs || 0} ms</div>
      `,
    });
  } else if (cache.checkedInMs != null) {
    const scoreTxt = cache.topScore != null ? ` · top ${(cache.topScore).toFixed(2)}` : "";
    steps.push({
      tier: "cache", cls: "miss",
      summary: `miss${scoreTxt} — fell through to full agent loop`,
      detail: `
        <div class="mem-item">
          <span class="mem-name">$vectorSearch</span> on <span class="mono">semantic_cache</span> found no match above
          0.95 ${cache.topScore != null ? `(best ${(cache.topScore).toFixed(4)})` : ""}.
        </div>
        <div class="mem-item"><span class="muted">checked in:</span> ${cache.checkedInMs || 0} ms</div>
        ${cache.stored ? `<div class="mem-item">Result cached for future turns (TTL 24h) — id <span class="mono">${escapeHtml(cache.storedAs || "")}</span></div>` : ""}
      `,
    });
  }

  const sess = mu.session || {};
  steps.push({
    tier: "session", cls: sess.priorTurns > 0 ? "hit" : "",
    summary: sess.priorTurns > 0
      ? `${sess.priorTurns} prior turn${sess.priorTurns === 1 ? "" : "s"} loaded`
      : "new session",
    detail: `
      <div class="mem-item"><span class="muted">sessionId:</span> <span class="mono">${escapeHtml(sess.sessionId || state.sessionId || "—")}</span></div>
      <div class="mem-item"><span class="muted">turn count:</span> ${sess.turnCount || 0}</div>
      <div class="mem-item"><span class="muted">summary compressed:</span> ${sess.hasSummary ? "yes" : "no"}</div>
      <div class="mem-item muted">Backed by <span class="mono">chat_sessions</span> collection.</div>
    `,
  });

  const wm = mu.workingMemory || {};
  if (wm.toolCalls > 0 || (wm.trace && wm.trace.length)) {
    const traceHtml = (wm.trace || []).map((t, i) => `
      <div class="mem-item">
        <span class="mem-score">${i + 1}.</span>
        <code>${escapeHtml(t.name)}</code>
        <span class="muted">(${escapeHtml(JSON.stringify(t.input || {}))})</span>
      </div>
    `).join("");
    steps.push({
      tier: "working", cls: "cool",
      summary: `${wm.toolCalls} tool call${wm.toolCalls === 1 ? "" : "s"} · ${wm.hopsUsed} hop${wm.hopsUsed === 1 ? "" : "s"}`,
      detail: traceHtml || `<div class="mem-empty">No tool calls issued.</div>`,
    });
  }

  const ep = mu.episodic || [];
  if (ep.length) {
    steps.push({
      tier: "episodic", cls: "hit",
      summary: `${ep.length} match${ep.length === 1 ? "" : "es"} recalled`,
      detail: ep.map(m => `
        <div class="mem-item">
          <span class="mem-score">${(m.score || 0).toFixed(2)}</span>
          ${escapeHtml(m.text || "")}
          ${(m.entities || []).length ? `<div class="muted small" style="margin-top:2px">entities: ${(m.entities || []).map(e => `<code>${escapeHtml(e)}</code>`).join(", ")}</div>` : ""}
        </div>
      `).join(""),
    });
  }

  const pr = mu.procedural || [];
  if (pr.length) {
    steps.push({
      tier: "procedural", cls: "hit",
      summary: `${pr.length} playbook${pr.length === 1 ? "" : "s"} recalled`,
      detail: pr.map(p => `
        <div class="mem-item">
          <span class="mem-score">${(p.score || 0).toFixed(2)}</span>
          <span class="mem-name">${escapeHtml(p.name || "")}</span>
          <div class="muted small" style="margin-top:2px">trigger: ${escapeHtml(p.trigger || "")}</div>
          ${(p.steps || []).length ? `<div class="muted small" style="margin-top:3px">${p.steps.map((s, i) => `${i + 1}. ${escapeHtml(s)}`).join("<br/>")}</div>` : ""}
          ${(p.appliesTo || []).length ? `<div class="muted small" style="margin-top:2px">applies to: ${p.appliesTo.map(a => `<code>${escapeHtml(a)}</code>`).join(", ")}</div>` : ""}
        </div>
      `).join(""),
    });
  }

  const sst = mu.shortTermShared || [];
  if (sst.length) {
    steps.push({
      tier: "shift", cls: "warm",
      summary: `${sst.length} shift note${sst.length === 1 ? "" : "s"} pulled from blackboard`,
      detail: sst.map(m => `
        <div class="mem-item">
          <span class="mem-scope">${escapeHtml(m.scope || "plant")}</span>
          ${escapeHtml(m.text || "")}
          <div class="muted small" style="margin-top:2px">by ${escapeHtml(m.createdBy || "—")}${m.expiresAt ? ` · expires ${new Date(m.expiresAt).toLocaleString()}` : ""}</div>
        </div>
      `).join(""),
    });
  }

  const lst = mu.longTermShared || [];
  if (lst.length) {
    steps.push({
      tier: "team", cls: "cool",
      summary: `${lst.length} institutional fact${lst.length === 1 ? "" : "s"} recalled`,
      detail: lst.map(m => `
        <div class="mem-item">
          <span class="mem-score">${(m.score || 0).toFixed(2)}</span>
          <span class="mem-scope">${escapeHtml(m.scope || "plant")}</span>
          ${escapeHtml(m.text || "")}
          <div class="muted small" style="margin-top:2px">by ${escapeHtml(m.createdBy || "—")}</div>
        </div>
      `).join(""),
    });
  }

  const ext = mu.extraction || {};
  if (ext.scheduled || ext.skippedReason) {
    steps.push({
      tier: "extractor", cls: "",
      summary: ext.scheduled ? "queued in background" : `skipped (${ext.skippedReason})`,
      detail: ext.scheduled
        ? `<div class="mem-item">A background Bedrock call analyses this exchange for durable facts (episodic events, decisions, preferences, or repeatable procedures) and persists them with a fresh embedding into <code>memories</code> or <code>procedures</code>.</div>`
        : `<div class="mem-item">Extraction skipped (${ext.skippedReason}).</div>`,
    });
  }

  return steps;
}

function formatMemoryTimings(t) {
  if (!t) return "";
  const parts = [];
  if (t.embedMs != null) parts.push(`embed ${t.embedMs}ms`);
  if (t.cacheMs != null) parts.push(`cache ${t.cacheMs}ms`);
  if (t.session != null) parts.push(`session ${t.session}ms`);
  if (t.episodic != null) parts.push(`episodic ${t.episodic}ms`);
  if (t.procedural != null) parts.push(`procedural ${t.procedural}ms`);
  if (t.shortTermShared != null) parts.push(`shift ${t.shortTermShared}ms`);
  if (t.longTermShared != null) parts.push(`team ${t.longTermShared}ms`);
  if (t.totalMs != null) parts.push(`total ${t.totalMs}ms`);
  return parts.join(" · ");
}

// Minimal one-line summary shown inline in the chat bubble. Clicking it jumps
// straight to this turn's full sequential trace in the Agent Memory tab.
function renderMemoryMini(mu, turnId) {
  if (!mu) return "";
  const steps = buildMemorySteps(mu);
  const cacheHit = !!(mu.cache && mu.cache.hit);
  const totalMs = (mu.timings || {}).totalMs;
  const label = cacheHit
    ? "answered from cache"
    : `${steps.length} memory source${steps.length === 1 ? "" : "s"} checked`;
  return `
    <div class="chat-memory-mini" data-turn-link="${turnId}" title="Open the full trace in Agent Memory">
      <span class="mem-mini-dot ${cacheHit ? "hit" : ""}"></span>
      <span>${escapeHtml(label)}${totalMs != null ? ` · ${totalMs}ms` : ""}</span>
      <span class="mem-mini-view">Agent Memory ›</span>
    </div>
  `;
}

// Store the full per-turn trace for the Agent Memory tab, keep its badge
// count current, and live-refresh the tab if it's already open.
function recordMemoryTurn(prompt, mu) {
  const turnId = ++state.memoryTurnSeq;
  state.memoryLog.push({ id: turnId, ts: Date.now(), prompt, mu });
  if (state.memoryLog.length > 100) state.memoryLog.shift();
  if (mongoEls.tabMemCount) mongoEls.tabMemCount.textContent = String(state.memoryLog.length);
  if (mongoModal.open && mongoModal.tab === "memory") renderAgentMemoryTab({ scrollToLatest: true });
  return turnId;
}

// Full sequential list — one card per turn, oldest first (same order as the
// chat), each listing the memory tiers touched as a numbered list instead of
// badges. Lives inside the MongoDB Live Query Monitor's "Agent Memory" tab.
function renderAgentMemoryTab(opts = {}) {
  const body = mongoEls.memoryBody;
  if (!body) return;
  if (!state.memoryLog.length) {
    body.innerHTML = `<div class="mongo-empty">No copilot turns yet.<br/><span class="small">Ask the factory copilot a question to see its memory trace here.</span></div>`;
    return;
  }
  body.innerHTML = state.memoryLog.map(turn => {
    const steps = buildMemorySteps(turn.mu);
    const t = new Date(turn.ts);
    const tstr = t.toLocaleTimeString("en-GB", { hour12: false });
    const stepsHtml = steps.map((s, i) => `
      <li class="mem-step ${s.cls}" data-step="${i}">
        <span class="mem-step-num">${i + 1}</span>
        <span class="mem-step-label">${escapeHtml((TIER_META[s.tier] || {}).label || s.tier)}</span>
        <span class="mem-step-tag">${escapeHtml((TIER_META[s.tier] || {}).tierLabel || "")}</span>
        <span class="mem-step-summary">${escapeHtml(s.summary)}</span>
        <div class="mem-step-detail">${s.detail}</div>
      </li>
    `).join("");
    const timings = formatMemoryTimings(turn.mu && turn.mu.timings);
    return `
      <div class="mem-turn" data-turn="${turn.id}">
        <div class="mem-turn-head">
          <span class="mem-turn-index">#${turn.id}</span>
          <span class="mem-turn-time">${tstr}</span>
          <span class="mem-turn-prompt">${escapeHtml(turn.prompt || "")}</span>
        </div>
        <ol class="mem-turn-steps">${stepsHtml || `<li class="mem-empty">No memory retrieved this turn.</li>`}</ol>
        ${timings ? `<div class="mem-turn-timings">${timings}</div>` : ""}
      </div>
    `;
  }).join("");

  if (opts.scrollToLatest) body.scrollTop = body.scrollHeight;
}

// Expand/collapse an individual step's detail, and jump from a chat bubble's
// mini summary straight to its turn in the Agent Memory tab.
document.addEventListener("click", (e) => {
  const step = e.target.closest(".mem-step[data-step]");
  if (step) {
    step.classList.toggle("open");
    return;
  }
  const link = e.target.closest(".chat-memory-mini[data-turn-link]");
  if (link) {
    const turnId = link.dataset.turnLink;
    openMongoModal();
    switchMongoTab("memory");
    requestAnimationFrame(() => {
      const el = mongoEls.memoryBody && mongoEls.memoryBody.querySelector(`.mem-turn[data-turn="${CSS.escape(turnId)}"]`);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        el.classList.add("flash");
        setTimeout(() => el.classList.remove("flash"), 1400);
      }
    });
  }
});

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// Minimal markdown subset: tables, bold, italic, code, line breaks.
function mdToHtml(md) {
  if (!md) return "";
  const lines = md.split(/\n/);
  const out = [];
  let i = 0;
  while (i < lines.length) {
    if (lines[i].trim().startsWith("|") && i + 1 < lines.length && /\|\s*-{3,}/.test(lines[i + 1])) {
      const head = splitRow(lines[i]);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(splitRow(lines[i]));
        i++;
      }
      out.push(
        `<table><thead><tr>${head.map(h => `<th>${inline(h)}</th>`).join("")}</tr></thead><tbody>` +
        rows.map(r => `<tr>${r.map(c => `<td>${inline(c)}</td>`).join("")}</tr>`).join("") +
        `</tbody></table>`
      );
      continue;
    }
    out.push(inline(lines[i]));
    i++;
  }
  return out.join("<br/>");
}

function splitRow(line) {
  return line.replace(/^\||\|$/g, "").split("|").map(c => c.trim());
}

function inline(s) {
  if (!s) return "";
  let h = escapeHtml(s);
  h = h.replace(/`([^`]+)`/g, "<code>$1</code>");
  h = h.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  h = h.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  return h;
}

// Delegated handler for the info popover (?) buttons.
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-info-btn]");
  const pop = e.target.closest("[data-info-pop]");
  // Close all open popovers first
  if (!pop) {
    for (const p of document.querySelectorAll(".info-pop.open")) p.classList.remove("open");
  }
  if (btn) {
    e.stopPropagation();
    const target = btn.parentElement.querySelector("[data-info-pop]");
    if (target) target.classList.toggle("open");
  }
});

// ---------------------------------------------------------------------------
// Memory drawer
// ---------------------------------------------------------------------------
const memoryDrawer = {
  activeTab: "chat_sessions",
  snapshot: null,
  loading: false,
};

document.getElementById("memory-drawer-head").addEventListener("click", () => {
  const el = document.getElementById("memory-drawer");
  el.classList.toggle("collapsed");
  if (!el.classList.contains("collapsed")) {
    loadMemorySnapshot();
  }
});

for (const btn of document.querySelectorAll(".mem-tab")) {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".mem-tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    memoryDrawer.activeTab = btn.dataset.tab;
    renderMemoryDrawer();
  });
}

async function loadMemorySnapshot() {
  if (memoryDrawer.loading) return;
  memoryDrawer.loading = true;
  const body = document.getElementById("memory-drawer-body");
  body.innerHTML = `<div class="mem-empty"><span class="spinner"></span>Loading…</div>`;
  try {
    const r = await fetch(apiUrl("memory?limit=25"));
    if (!r.ok) throw new Error(await r.text());
    memoryDrawer.snapshot = await r.json();
    renderCounts();
    renderMemoryDrawer();
  } catch (e) {
    body.innerHTML = `<div class="mem-empty">Failed to load: ${escapeHtml(String(e))}</div>`;
  } finally {
    memoryDrawer.loading = false;
  }
}

function renderCounts() {
  const el = document.getElementById("memory-drawer-counts");
  const counts = (memoryDrawer.snapshot || {}).counts || {};
  const order = ["chat_sessions", "semantic_cache", "memories", "procedures", "shift_context", "team_memory"];
  const labels = {
    chat_sessions: "sess",
    semantic_cache: "cache",
    memories: "epi",
    procedures: "proc",
    shift_context: "shift",
    team_memory: "team",
  };
  el.innerHTML = order.map(k => {
    const n = counts[k] || 0;
    const cls = n ? "" : "zero";
    return `<span class="drawer-count ${cls}">${labels[k]} ${n}</span>`;
  }).join("");
}

function renderMemoryDrawer() {
  const body = document.getElementById("memory-drawer-body");
  const snap = memoryDrawer.snapshot;
  if (!snap) return;
  const rows = snap[memoryDrawer.activeTab] || [];
  if (!rows.length) {
    body.innerHTML = `<div class="mem-empty">No entries in <code>${memoryDrawer.activeTab}</code> yet.</div>`;
    return;
  }
  body.innerHTML = rows.map(r => renderMemoryRow(memoryDrawer.activeTab, r)).join("");
}

function renderMemoryRow(tab, r) {
  const id = r._id || "";
  const created = r.createdAt || r.updatedAt || "";
  const createdStr = created ? new Date(created).toLocaleString() : "";
  const head = `<div class="mem-row-head"><span>${escapeHtml(id)}</span><span>${escapeHtml(createdStr)}</span></div>`;
  let bodyHtml = "";
  let meta = "";
  switch (tab) {
    case "chat_sessions": {
      const last = (r.messages || [])[0] || {};
      const um = (last.userMessage || {}).text || "";
      const am = (last.assistantMessage || {}).text || "";
      bodyHtml = um
        ? `<strong>User:</strong> ${escapeHtml(um)}<br/><strong>Assistant:</strong> ${escapeHtml(am)}`
        : "(session exists but no messages yet)";
      meta = `turns: ${r.turnCount || 0}${r.summary ? " · summarized" : ""}`;
      break;
    }
    case "semantic_cache": {
      bodyHtml = `<strong>Prompt:</strong> ${escapeHtml(r.promptText || "")}<br/><strong>Answer:</strong> ${escapeHtml((r.answer || "").slice(0, 240))}${(r.answer || "").length > 240 ? "…" : ""}`;
      meta = `hits: ${r.hits || 0} · expires: ${r.expiresAt ? new Date(r.expiresAt).toLocaleString() : "—"}`;
      break;
    }
    case "memories": {
      bodyHtml = escapeHtml(r.text || "");
      const ents = (r.entities || []).join(", ");
      meta = `kind: ${r.kind || "episodic"} · source: ${r.source || "—"}${ents ? " · entities: " + escapeHtml(ents) : ""}`;
      break;
    }
    case "procedures": {
      const steps = (r.steps || []).map((s, i) => `${i + 1}. ${escapeHtml(s)}`).join("<br/>");
      bodyHtml = `<strong>${escapeHtml(r.name || "")}</strong><br/>${escapeHtml(r.trigger || "")}${steps ? "<br/>" + steps : ""}`;
      meta = `applies: ${(r.appliesTo || []).join(", ") || "any"} · source: ${r.source || "—"} · used: ${r.usageCount || 0}×`;
      break;
    }
    case "shift_context": {
      bodyHtml = `<span class="mem-scope">${escapeHtml(r.scope || "plant")}</span>${escapeHtml(r.text || "")}`;
      meta = `shift: ${r.shift || "—"} · by ${escapeHtml(r.createdBy || "—")}${r.expiresAt ? " · expires " + new Date(r.expiresAt).toLocaleString() : ""}`;
      break;
    }
    case "team_memory": {
      bodyHtml = `<span class="mem-scope">${escapeHtml(r.scope || "plant")}</span>${escapeHtml(r.text || "")}`;
      meta = `by ${escapeHtml(r.createdBy || "—")} · source: ${r.source || "—"}`;
      break;
    }
    default:
      bodyHtml = escapeHtml(JSON.stringify(r).slice(0, 240));
  }
  return `
    <div class="mem-row">
      ${head}
      <div class="mem-row-body">${bodyHtml}</div>
      ${meta ? `<div class="mem-row-meta">${meta}</div>` : ""}
    </div>
  `;
}

// Refresh drawer counts periodically when open
setInterval(() => {
  const el = document.getElementById("memory-drawer");
  if (el && !el.classList.contains("collapsed")) loadMemorySnapshot();
}, 15000);

// ---------------------------------------------------------------------------
// MongoDB Live Query Dissector modal
// ---------------------------------------------------------------------------
const mongoModal = {
  open: false,
  paused: false,
  timer: null,
  hideInserts: false,
  hideUpdates: false,
  collectionFilter: null,
  lastRenderedIds: new Set(),
  expandedIds: new Set(), // op ids currently expanded — survives the 1s poll refresh
  tab: "live", // "live" | "memory"
};

const mongoEls = {
  fab:         document.getElementById("mongo-fab"),
  fabRate:     document.getElementById("mongo-fab-rate"),
  scrim:       document.getElementById("mongo-modal-scrim"),
  modal:       document.getElementById("mongo-modal"),
  close:       document.getElementById("mongo-modal-close"),
  pause:       document.getElementById("mongo-modal-pause"),
  clear:       document.getElementById("mongo-modal-clear"),
  hideIns:     document.getElementById("mongo-hide-inserts"),
  hideUpd:     document.getElementById("mongo-hide-updates"),
  body:        document.getElementById("mongo-modal-body"),
  memoryBody:  document.getElementById("mongo-modal-memory-body"),
  statOps:     document.getElementById("mongo-stat-ops"),
  statRate:    document.getElementById("mongo-stat-rate"),
  statDocs:    document.getElementById("mongo-stat-docs"),
  statDrate:   document.getElementById("mongo-stat-drate"),
  collChips:   document.getElementById("mongo-coll-chips"),
  collections: document.getElementById("mongo-modal-collections"),
  liveBadge:   document.getElementById("mongo-live-badge"),
  liveText:    document.getElementById("mongo-live-text"),
  tabLive:     document.getElementById("mongo-tab-live"),
  tabMemory:   document.getElementById("mongo-tab-memory"),
  tabMemCount: document.getElementById("mongo-tab-mem-count"),
  toolbarLive:   document.getElementById("mongo-toolbar-live"),
  toolbarMemory: document.getElementById("mongo-toolbar-memory"),
  memoryClear: document.getElementById("mongo-memory-clear"),
};

// Switch between "Live Queries" and "Agent Memory" tabs inside the monitor.
function switchMongoTab(tab) {
  mongoModal.tab = tab;
  mongoEls.tabLive.classList.toggle("active", tab === "live");
  mongoEls.tabMemory.classList.toggle("active", tab === "memory");
  mongoEls.body.style.display = tab === "live" ? "" : "none";
  mongoEls.memoryBody.style.display = tab === "memory" ? "" : "none";
  mongoEls.toolbarLive.style.display = tab === "live" ? "" : "none";
  mongoEls.toolbarMemory.style.display = tab === "memory" ? "" : "none";
  if (mongoEls.collections) mongoEls.collections.style.display = tab === "live" ? "" : "none";
  if (tab === "live") {
    pollMongoFeed();
  } else {
    renderAgentMemoryTab({ scrollToLatest: true });
  }
}
mongoEls.tabLive.addEventListener("click", () => switchMongoTab("live"));
mongoEls.tabMemory.addEventListener("click", () => switchMongoTab("memory"));
mongoEls.memoryClear.addEventListener("click", () => {
  state.memoryLog = [];
  if (mongoEls.tabMemCount) mongoEls.tabMemCount.textContent = "0";
  renderAgentMemoryTab();
});

mongoEls.fab.addEventListener("click", openMongoModal);
mongoEls.close.addEventListener("click", closeMongoModal);
mongoEls.scrim.addEventListener("click", closeMongoModal);
mongoEls.pause.addEventListener("click", () => {
  mongoModal.paused = !mongoModal.paused;
  mongoEls.pause.textContent = mongoModal.paused ? "Resume" : "Pause";
  mongoEls.pause.classList.toggle("paused", mongoModal.paused);
  mongoEls.liveBadge.classList.toggle("paused", mongoModal.paused);
  mongoEls.liveText.textContent = mongoModal.paused ? "PAUSED" : "LIVE";
});
mongoEls.clear.addEventListener("click", async () => {
  try {
    await fetch(apiUrl("monitor/clear"), { method: "POST" });
    mongoModal.lastRenderedIds.clear();
    mongoModal.expandedIds.clear();
    mongoEls.body.innerHTML = `<div class="mongo-empty">Buffer cleared. Waiting for new operations…</div>`;
    pollMongoStats();
    pollMongoFeed();
  } catch (e) { /* ignore */ }
});
mongoEls.hideIns.addEventListener("change", () => { mongoModal.hideInserts = mongoEls.hideIns.checked; pollMongoFeed(); });
mongoEls.hideUpd.addEventListener("change", () => { mongoModal.hideUpdates = mongoEls.hideUpd.checked; pollMongoFeed(); });

// Escape key closes the modal
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && mongoModal.open) closeMongoModal();
});

// The FAB rate pill is polled by _upgradeFabRate below (defined further down
// so it can reuse the compact formatter).

function openMongoModal() {
  mongoModal.open = true;
  mongoEls.scrim.classList.add("open");
  mongoEls.modal.classList.add("open");
  mongoModal.lastRenderedIds.clear();
  pollMongoStats();
  if (mongoModal.tab === "live") pollMongoFeed();
  else renderAgentMemoryTab({ scrollToLatest: true });
  clearInterval(mongoModal.timer);
  mongoModal.timer = setInterval(() => {
    pollMongoStats();
    if (mongoModal.tab === "live" && !mongoModal.paused) pollMongoFeed();
  }, 1000);
}

function closeMongoModal() {
  mongoModal.open = false;
  mongoEls.scrim.classList.remove("open");
  mongoEls.modal.classList.remove("open");
  clearInterval(mongoModal.timer);
  mongoModal.timer = null;
}

async function pollMongoStats() {
  try {
    const r = await fetch(apiUrl("monitor/stats"));
    if (!r.ok) return;
    const d = await r.json();
    mongoEls.statOps.textContent   = fmtInt(d.opsTotal || 0);
    mongoEls.statRate.textContent  = (d.opsPerSec || 0).toFixed(d.opsPerSec >= 10 ? 0 : 1);
    mongoEls.statDocs.textContent  = fmtInt(d.docsWritten || 0);
    mongoEls.statDrate.textContent = fmtCompact(d.docsPerSec || 0);

    // Top collections as clickable chips
    const chips = (d.byCollection || []).map(c => {
      const active = mongoModal.collectionFilter === c.collection;
      return `<span class="mongo-coll-chip ${active ? "active" : ""}" data-coll="${escapeHtml(c.collection)}" title="${escapeHtml(c.label)}">${escapeHtml(c.collection)}<span class="mongo-coll-count">${fmtInt(c.count)}</span></span>`;
    }).join("");
    mongoEls.collChips.innerHTML = chips || `<span class="muted small">no ops yet</span>`;
    for (const chip of mongoEls.collChips.querySelectorAll(".mongo-coll-chip")) {
      chip.addEventListener("click", () => {
        const coll = chip.dataset.coll;
        mongoModal.collectionFilter = mongoModal.collectionFilter === coll ? null : coll;
        pollMongoStats();
        pollMongoFeed();
      });
    }
  } catch (e) { /* ignore */ }
}

async function pollMongoFeed() {
  try {
    const excl = [];
    if (mongoModal.hideInserts) excl.push("insert");
    if (mongoModal.hideUpdates) excl.push("update");
    const params = new URLSearchParams({ limit: "60" });
    if (excl.length) params.set("exclude", excl.join(","));
    if (mongoModal.collectionFilter) params.set("col", mongoModal.collectionFilter);
    const r = await fetch(apiUrl(`monitor/feed?${params}`));
    if (!r.ok) return;
    const d = await r.json();
    renderMongoFeed(d.ops || []);
  } catch (e) { /* ignore */ }
}

function renderMongoFeed(ops) {
  if (!ops.length) {
    mongoEls.body.innerHTML = `
      <div class="mongo-empty">
        No operations yet.<br/>
        <span class="small">Try starting the simulator, clicking around, or asking the copilot a question.</span>
      </div>`;
    return;
  }
  mongoEls.body.innerHTML = ops.map(o => renderMongoOp(o)).join("");
  // Wire expansion — track expanded ids so the 1s poll refresh below doesn't
  // wipe out a card the user just opened (it was rebuilding the whole list
  // from scratch every tick, closing anything expanded mid-read).
  for (const el of mongoEls.body.querySelectorAll(".mongo-op")) {
    const id = el.dataset.id;
    if (mongoModal.expandedIds.has(id)) el.classList.add("expanded");
    el.addEventListener("click", () => {
      const isOpen = el.classList.toggle("expanded");
      if (isOpen) mongoModal.expandedIds.add(id);
      else mongoModal.expandedIds.delete(id);
    });
  }
  // Keep the tracked set bounded to what's currently on screen.
  const visibleIds = new Set(ops.map(o => o.id));
  for (const id of mongoModal.expandedIds) {
    if (!visibleIds.has(id)) mongoModal.expandedIds.delete(id);
  }
}

function renderMongoOp(o) {
  const durClass = o.durationMs > 500 ? "veryslow" : o.durationMs > 100 ? "slow" : "";
  const dur = `${o.durationMs != null ? o.durationMs.toFixed(1) : "?"}ms`;
  const n = o.docsInBatch != null ? `${fmtInt(o.docsInBatch)} docs` :
            o.nReturned  != null ? `${fmtInt(o.nReturned)} docs` : "—";
  const t = new Date(o.ts);
  const tstr = t.toLocaleTimeString("en-GB", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" }) +
               `.${String(t.getMilliseconds()).padStart(3, "0")}`;
  return `
    <div class="mongo-op ${o.ok ? "" : "err"}" data-id="${escapeHtml(o.id)}">
      <div class="mongo-op-top">
        <span class="mongo-op-tag ${o.ok ? o.op : "err"}">${escapeHtml(o.op)}</span>
        <span class="mongo-op-coll">${escapeHtml(o.collection)}<span class="mongo-op-coll-label">${escapeHtml(o.collectionLabel || "")}</span></span>
        <span class="mongo-op-dur ${durClass}">${dur}</span>
      </div>
      <div class="mongo-op-code">${escapeHtml(o.code || "")}</div>
      ${o.purpose ? `<div class="mongo-op-purpose">${escapeHtml(o.purpose)}</div>` : ""}
      <div class="mongo-op-meta">
        <span>${tstr} · ${escapeHtml(o.database)}</span>
        <span>${n}</span>
      </div>
      <div class="mongo-op-details">
        ${o.error ? `<div class="mongo-op-key">error</div><pre>${escapeHtml(o.error)}</pre>` : ""}
        <div class="mongo-op-key">command preview</div>
        <pre>${escapeHtml(JSON.stringify(o.commandPreview || {}, null, 2))}</pre>
      </div>
    </div>
  `;
}

function fmtInt(n) {
  if (n == null) return "—";
  return Number(n).toLocaleString("en-US");
}
function fmtCompact(n) {
  if (n == null) return "—";
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(1) + "k";
  return Number(n).toFixed(n >= 10 ? 0 : 1);
}

// Also update the FAB's rate pill to show docs/sec when high
async function _upgradeFabRate() {
  try {
    const r = await fetch(apiUrl("monitor/stats"));
    const d = await r.json();
    const ops = d.opsPerSec || 0;
    const docs = d.docsPerSec || 0;
    // Prefer docs/sec if the sim is actively pumping writes
    const label = docs > ops * 5 ? `${fmtCompact(docs)}/s` : `${ops < 10 ? ops.toFixed(1) : Math.round(ops)}/s`;
    mongoEls.fabRate.textContent = label;
    mongoEls.fab.classList.toggle("pulse", ops > 0 || docs > 0);
  } catch (e) { /* ignore */ }
}
// Replace the earlier basic poll with the upgraded one.
setInterval(_upgradeFabRate, 1500);

bootstrap();
