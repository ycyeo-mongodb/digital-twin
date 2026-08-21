# Leafy Digital Twin — Smart Factory Demo

> Predictive and proactive monitoring for an automotive plant, built **purely on MongoDB Atlas** with **`voyage-4-large` embeddings served by the MongoDB AI Gateway** and **Amazon Bedrock `global.anthropic.claude-sonnet-4-5-20250929-v1:0`** (fronted by API Gateway + Lambda) for the chatbot.

**Why the indirection:** the FastAPI app holds **no AWS credentials**. The team's API Gateway routes `POST /digital_twin_llm` to a Lambda (`digital_twin_llm`) whose execution role has Bedrock permissions. Likewise embeddings are routed through `https://ai.mongodb.com/v1/embeddings` so the demo doesn't need a separate Voyage AI account.

---

## 1. Executive Summary

Modern car plants run 24/7 with razor-thin margins. A single unplanned hour of downtime on a body-in-white line can cost USD 50k–250k, and a paint defect batch can scrap dozens of vehicles. Most plants today are still **reactive** — they see problems only after a stoppage, a defect, or an operator complaint.

The **Leafy Digital Twin** flips the model from reactive to **predictive and proactive**:

- Every physical asset (welding robot, paint booth, conveyor, CNC, AGV, inspection station) has a **live digital twin document in MongoDB Atlas** that mirrors its state, history, and risk.
- High-frequency telemetry is **written directly to MongoDB Atlas time-series collections** — no Kinesis, no S3, no separate IoT broker in the demo path.
- **Atlas Triggers** (or a lightweight worker) recompute risk scores and raise events as state changes.
- Maintenance manuals, work orders, technician notes, and past incident reports are embedded with **Voyage AI `voyage-4-large`** and indexed in **MongoDB Atlas Vector Search** — the *same* cluster.
- A natural-language chatbot, powered by **Amazon Bedrock Claude Sonnet 4.5** via the **global cross-region inference profile**, lets operators, maintenance leads, and executives ask plain-English questions about asset health, production risk, and recommended actions.

**Business outcomes:**

| Outcome | Typical Impact |
|---|---|
| Unplanned downtime | -25% to -40% |
| Mean time to repair (MTTR) | -30% |
| First-pass yield | +2 to +5 pp |
| Maintenance labor cost | -15% |
| Time-to-insight for a manager | minutes → seconds |

**Stack at a glance:**

| Layer | Choice |
|---|---|
| Operational store, time series, vector store | **MongoDB Atlas** (one cluster, three jobs) |
| Embedding model | **`voyage-4-large` via MongoDB AI Gateway** (`https://ai.mongodb.com/v1/embeddings`, 1024 dims, cosine) |
| LLM | **Amazon Bedrock `global.anthropic.claude-sonnet-4-5-20250929-v1:0`** via team API Gateway + Lambda |
| App / API | **FastAPI** (Python) |
| 3D shop floor | **Three.js** in the browser |
| Live updates | MongoDB **Change Streams** → SSE to browser |

---

## 2. Demo Storyline

**Setting:** "Leafy Motors" — a fictional EV plant. Two assembly lines, 380 connected assets, ~1,100 vehicles/day.

**Act 1 — The morning standup (Reactive world).** The Plant Manager walks the floor. Line 3 is running 8% below target. Nobody knows why. Maintenance is firefighting a conveyor that just tripped. The paint shop reports an uptick in orange-peel defects but can't tell which booth.

**Act 2 — The 3D shop floor (Visibility).** We open the Leafy Digital Twin console. A live **Three.js model of the plant** shows **WeldBot-A12** glowing amber (risk 0.78), **PaintBooth-2** glowing yellow (drifting temperature), and **Conveyor-C3** pulsing red (just tripped). Every asset is clickable.

**Act 3 — Predictive insight (Why).** Click WeldBot-A12. Its twin shows vibration on spindle axis 2 has been climbing 0.04 mm/s per shift for 6 days. The system predicts **bearing wear, ~72h to threshold**. A similar pattern preceded a failure on WeldBot-A07 last March — surfaced automatically via Atlas Vector Search over historic incidents.

**Act 4 — Ask the factory (Chatbot).** The Maintenance Lead types: *"Which assets are most likely to fail in the next 7 days, and which work orders should I open tonight?"* Claude Sonnet 4.5 answers with a ranked list, cites the relevant twins and manual sections, and offers to open work orders directly.

**Act 5 — Proactive action (Closing the loop).** We approve the recommendation. The system opens a CMMS work order, schedules it for the next planned changeover, pre-stages the bearing kit from the AGV, and notifies the technician. Line 3's throughput shortfall is traced to a 4°C drift in PaintBooth-2 that's slowing flash-off — the chatbot recommends a setpoint adjustment, and we accept.

**Act 6 — Executive view (Business value).** The Plant Executive sees a portfolio view: predicted downtime avoided this week (14.5 hours, ~$1.8M), open risks, and a quality forecast showing the paint defect trend turning down within 2 shifts.

---

## 3. End-to-End Architecture (Purely MongoDB Atlas)

```
                ┌────────────────────────────────────────────────────────┐
                │              FACTORY FLOOR / EDGE                       │
                │                                                          │
   Welders ──┐  │  PLC / OPC-UA ──► Edge agent (Python)                   │
   Booths  ──┤  │                    pymongo driver                        │
   Conveyors┤  │                       │                                    │
   CNCs    ──┼──┼───────────────────────┼──── TLS / mongodb+srv ───────────┐│
   AGVs    ──┤  │                       │                                  ││
   Inspect ──┘  │                       ▼                                  ││
                └───────────────────────────────────────────────────────────┘│
                                                                            │
                              ┌─────────────────────────────────────────────▼──────┐
                              │                     MongoDB Atlas                   │
                              │                                                     │
                              │  Database: leafy_factory                            │
                              │  ─ telemetry_ts   (time series, 90-day TTL)         │
                              │  ─ twins          (one doc per asset, live state)   │
                              │  ─ events         (alerts, anomalies, incidents)    │
                              │  ─ work_orders    (CMMS)                            │
                              │  ─ knowledge      (manuals, SOPs, notes + vector)   │
                              │  ─ production     (batches, VINs)                   │
                              │  ─ chat_audit     (every tool call + answer)        │
                              │                                                     │
                              │  Atlas features used:                               │
                              │  ─ Time Series collections                          │
                              │  ─ Atlas Vector Search ($vectorSearch, cosine 1024) │
                              │  ─ Atlas Search ($search) for keyword + filters     │
                              │  ─ Change Streams (live UI updates)                 │
                              │  ─ Atlas Triggers (risk re-score on telemetry write)│
                              │  ─ Atlas Data Federation (optional cold archive)    │
                              └────────┬──────────────────────────┬─────────────────┘
                                       │ Change Streams           │ $vectorSearch
                                       ▼                          │
                                ┌──────────────┐                  │
                                │  FastAPI app │ ◄────────────────┘
                                │  ─ /api/twins                       
                                │  ─ /api/telemetry                  
                                │  ─ /api/events                      
                                │  ─ /api/chat (Bedrock Claude 4.5)   
                                │  ─ /api/stream (SSE)                
                                └──────┬───────┘
                                       │
                          ┌────────────┼────────────────────────────────┐
                          │            │                                 │
                          ▼            ▼                                 ▼
              Voyage AI         Amazon Bedrock                    Three.js Browser UI
              voyage-4-large    global.anthropic.                  ─ 3D shop floor
              (HTTPS)           claude-sonnet-4-5-                  ─ Twin detail
                                20250929-v1:0                       ─ Chat panel
                                (tool-use / Converse API)           ─ Live SSE feed
```

### Why this is "purely MongoDB Atlas"

| Job most architectures spread across many services | What we use in Atlas |
|---|---|
| Hot telemetry buffer (Kinesis / Kafka) | **Direct write into a time-series collection** (Atlas absorbs the writes; TTL handles aging) |
| Long-term cold archive (S3) | **Atlas Online Archive** (one toggle, queryable in place) |
| Event bus (EventBridge / Kafka) | **Change Streams** + **Atlas Triggers** |
| Scoring runtime (Lambda / Glue) | **Atlas Triggers** with embedded JS / external HTTPS for ML |
| Vector store (Pinecone / OpenSearch) | **Atlas Vector Search** in the same cluster |
| Keyword search (Elastic / OpenSearch) | **Atlas Search** ($search) |
| Pub/sub to UI (AppSync / WebSocket) | **Change Streams** → FastAPI SSE |

Bedrock and Voyage AI remain external because they are *model providers*, not data stores. Everything else lives in Atlas.

### Component responsibilities

| Component | Responsibility |
|---|---|
| Edge / simulator (Python `simulator.py`) | Generate plausible telemetry per asset; write directly to `telemetry_ts`; update `twins.currentState`; run light rule-based risk re-scoring |
| MongoDB Atlas (M10+ in demo, M30+ in prod) | All data: documents, time series, vectors; Change Streams; Triggers |
| Atlas Trigger `risk_recalc` | On `telemetry_ts` insert → recompute risk, write back to twin; raise event if threshold crossed |
| Atlas Vector Search index `kb_vec` (1024-dim cosine) on `knowledge.vector` | Semantic retrieval over manuals, SOPs, notes |
| Atlas Vector Search index `evt_vec` (1024-dim cosine) on `events.embedding` | "Similar past incidents" |
| Voyage AI `voyage-4-large` | Document and query embeddings (1024 dims) |
| FastAPI `app.py` | REST + SSE API for the UI; chat orchestrator that calls Bedrock |
| Bedrock Claude Sonnet 4.5 (global profile) | Tool-using LLM that answers natural language questions |
| Browser (Three.js + vanilla JS) | 3D shop floor, twin detail panel, chatbot panel, live SSE updates |

---

## 4. Data Flow — From Sensor to User Query

**A. Telemetry ingest (continuous)**

1. The edge agent (in the demo, `simulator.py`) reads PLC/OPC-UA values.
2. It writes each sample as one document into the `telemetry_ts` time-series collection via the standard MongoDB driver (`pymongo`). No Kinesis, no IoT Core, no S3 in the demo path.
3. The same write **upserts** the asset's twin in `twins`, refreshing `currentState.metrics` and `currentState.lastTelemetryAt`. The twin is always live (~1 s latency end-to-end).

**B. Predictive scoring (every write or every N seconds)**

4. An **Atlas Trigger** on `telemetry_ts` (or a tight loop in `simulator.py`) reads the recent window for the asset, applies a rule + ML model, and writes `predictedRisk`, `predictedFailureWindow`, and `recommendedAction` back onto the twin.
5. If risk crosses a threshold, an event is inserted into `events` and a short text summary is embedded with **Voyage `voyage-4-large`** so it becomes searchable in the `evt_vec` vector index.

**C. Knowledge ingestion (one-time + on-change)**

6. Manuals, SOPs, prior incident write-ups, and technician notes are chunked (≈800 tokens, 100 overlap), embedded with `voyage-4-large` (1024-dim, `input_type="document"`), and inserted into `knowledge` with a `vector` field.

**D. Live UI updates**

7. The FastAPI process opens a **Change Stream** on `twins` and `events` and **multiplexes the events over SSE** to every connected browser. The 3D scene mutates the matching asset's color, pulse, and label without polling.

**E. User query (chatbot)**

8. The browser POSTs the user prompt to `/api/chat`.
9. The orchestrator builds a Bedrock **Converse** request to `global.anthropic.claude-sonnet-4-5-20250929-v1:0` with a system prompt and the tool schemas.
10. Claude returns one or more `tool_use` blocks; the orchestrator executes each one against MongoDB:
    - `query_twins(filter)` — structured query
    - `get_telemetry(assetId, window, metrics)` — `$bucketAuto` aggregation on `telemetry_ts`
    - `vector_search(query, k, filter)` — Voyage embed → `$vectorSearch` on `knowledge` (or `events`)
    - `open_work_order(...)` — insert into `work_orders` (gated by role + user confirmation)
11. The tool results are returned to Claude in a follow-up `Converse` call; Claude produces the final grounded answer with citations.
12. Every step (prompt, tool inputs, tool outputs, final answer) is appended to `chat_audit`.

---

## 5. MongoDB Data Model

Database: `leafy_factory`.

### 5.1 `twins` — one document per physical asset

```json
{
  "_id": "WELD-A12",
  "type": "welding_robot",
  "model": "FANUC R-2000iC/210L",
  "line": "BIW-L3",
  "station": "ST-040",
  "location": { "x": 142.5, "y": 88.1, "z": 0, "bay": "B2" },
  "installedAt": "2021-06-14",
  "currentState": {
    "status": "running",
    "mode": "auto",
    "lastTelemetryAt": "2026-06-05T14:22:17Z",
    "metrics": {
      "spindle_temp_c": 62.4,
      "vibration_axis2_mm_s": 4.8,
      "current_a": 18.2,
      "cycles_today": 1187,
      "weld_quality_index": 0.972
    }
  },
  "predictedRisk": {
    "score": 0.78,
    "label": "high",
    "topFactor": "axis2_vibration_drift",
    "predictedFailureWindow": { "hoursMin": 48, "hoursMax": 96 },
    "modelVersion": "vib-rul-2026.05",
    "scoredAt": "2026-06-05T14:20:00Z"
  },
  "recommendedAction": {
    "action": "replace_axis2_bearing_kit",
    "partNumber": "FANUC-BRG-A2-9921",
    "estDowntimeMin": 45,
    "suggestedWindow": "2026-06-07T22:00:00Z",
    "confidence": 0.86,
    "evidence": [
      { "type": "incident", "id": "INC-2025-03-14-A07" },
      { "type": "manual",   "id": "MAN-FANUC-R2000-CH7", "section": "7.4.2" }
    ]
  },
  "production": {
    "currentBatch": "BATCH-EV5-20260605-S2",
    "currentVin": "1NS4EV5A0RP012347"
  },
  "maintenance": {
    "lastPmAt": "2026-05-12",
    "nextPmDue": "2026-07-12",
    "openWorkOrders": ["WO-77821"]
  },
  "tags": ["body-in-white", "critical-path"]
}
```

### 5.2 `telemetry_ts` — Atlas time series

```js
db.createCollection("telemetry_ts", {
  timeseries: {
    timeField: "ts",
    metaField: "asset",
    granularity: "seconds"
  },
  expireAfterSeconds: 60 * 60 * 24 * 90
})
```

```json
{
  "ts": "2026-06-05T14:22:17.412Z",
  "asset": { "id": "WELD-A12", "line": "BIW-L3", "type": "welding_robot" },
  "metrics": {
    "spindle_temp_c": 62.4,
    "vibration_axis2_mm_s": 4.8,
    "current_a": 18.2,
    "errorCode": null
  }
}
```

### 5.3 `events` — alerts and historical incidents

```json
{
  "_id": "EVT-2026-06-05-00184",
  "ts": "2026-06-05T14:20:01Z",
  "assetId": "WELD-A12",
  "line": "BIW-L3",
  "severity": "high",
  "kind": "predicted_failure",
  "summary": "Axis-2 vibration trending toward bearing wear threshold",
  "metrics": { "vibration_axis2_mm_s": 4.8, "slope_mm_s_per_shift": 0.041 },
  "status": "open",
  "linkedWorkOrder": null,
  "embedding": [/* 1024 floats from voyage-4-large */]
}
```

### 5.4 `work_orders`, 5.5 `knowledge`, 5.6 `production`, 5.7 `chat_audit`

(See `samples/` for full example documents.)

### 5.8 Indexes

| Collection | Index | Purpose |
|---|---|---|
| `twins` | `{ line:1, "predictedRisk.score":-1 }` | Heat map sort |
| `twins` | `{ type:1, "currentState.status":1 }` | Dashboards |
| `telemetry_ts` | auto (time series) | Range scans |
| `events` | `{ status:1, severity:1, ts:-1 }` | Active alert feed |
| `work_orders` | `{ assetId:1, status:1 }` | Twin → WO join |
| `knowledge` | **Atlas Vector Search** `kb_vec` on `vector` (cosine, 1024) | Semantic retrieval |
| `knowledge` | `{ assetTypes:1, source:1 }` | Pre-filter for vector search |
| `events` | **Atlas Vector Search** `evt_vec` on `embedding` (cosine, 1024) | "Similar past incidents" |

Vector index JSON:

```json
{
  "fields": [
    { "type": "vector", "path": "vector", "numDimensions": 1024, "similarity": "cosine" },
    { "type": "filter", "path": "assetTypes" },
    { "type": "filter", "path": "source" }
  ]
}
```

---

## 6. How Vector Search Is Used

Two vector indexes carry most of the semantic work:

1. **`knowledge.vector`** (index `kb_vec`) — manuals, SOPs, technician notes, prior incident write-ups.
2. **`events.embedding`** (index `evt_vec`) — short text summary of every historical event for "find similar past incidents".

Embedding call (Voyage AI):

```python
from voyageai import Client
voyage = Client(api_key=os.environ["VOYAGE_API_KEY"])
emb = voyage.embed(
    texts=[chunk_text],
    model="voyage-4-large",
    input_type="document"   # use "query" at retrieval time
).embeddings[0]
```

Hybrid retrieval inside the chatbot orchestrator:

```js
db.knowledge.aggregate([
  { $vectorSearch: {
      index: "kb_vec",
      path: "vector",
      queryVector: qEmb,
      numCandidates: 200,
      limit: 8,
      filter: { assetTypes: "welding_robot" }
  }},
  { $project: { title:1, section:1, text:1, score:{$meta:"vectorSearchScore"} } }
])
```

The orchestrator combines this with a structured query on `twins` and a time-series aggregation on `telemetry_ts`, then hands all three result sets to Claude as context.

---

## 7. How Bedrock and the Chatbot Work

**Model:** `global.anthropic.claude-sonnet-4-5-20250929-v1:0` (Bedrock global cross-region inference profile — automatically routes to the lowest-latency region with capacity).

**Why Sonnet 4.5:** strong tool-use, long context, accurate citations, fast enough for an interactive chat.

**Orchestrator pattern (tool-use over Converse API):**

```
User prompt
   │
   ▼
FastAPI → Bedrock Converse (system prompt + tools)
                   │  returns tool_use blocks
                   ▼
   ┌───────────────┼────────────────┬────────────────┐
   ▼               ▼                ▼                ▼
query_twins   get_telemetry   vector_search   open_work_order
(mongo find)  ($bucketAuto    (Voyage embed   (insert, gated
              on telemetry_ts) + $vectorSearch) by role + confirm)
   │               │                │                │
   └───────────────┴────────┬───────┴────────────────┘
                            ▼
              Bedrock Converse (tool_result blocks)
                            │
                            ▼
                  Final grounded answer + citations
                            │
                            ▼
                 Browser renders answer + action buttons
                            │
                            ▼
                  All steps written to chat_audit
```

**System prompt (excerpt):**

> You are the Leafy Factory copilot. Always ground answers in the tools provided. Cite asset IDs, manual sections, and incident IDs. If a recommendation involves a write action (work order, setpoint change), ask the user to confirm. If telemetry contradicts a manual recommendation, flag the discrepancy.

**Guardrails:**

- Bedrock Guardrails block PII leakage from operator notes.
- `open_work_order` requires a confirmed POST from the UI; the LLM cannot call it autonomously.
- Every Converse turn (input, tool_use, tool_result, final) is appended to `chat_audit`.

---

## 8. Predictive and Proactive Monitoring Use Cases

| # | Asset | Predictive signal | Proactive action |
|---|---|---|---|
| 1 | Welding robot | Axis-2 vibration slope +0.04 mm/s per shift over 6 days | Open WO for bearing kit at next changeover; pre-stage parts |
| 2 | Paint booth | Inlet temp drifting -3.8°C from setpoint over 12 h | Adjust setpoint; flag last 40 vehicles for inspection |
| 3 | Conveyor | Motor current spikes 1.6× baseline on starts | Lubricate drive chain tonight; reduce acceleration ramp |
| 4 | CNC mill | Tool-wear acoustic signature crossing model threshold | Swap insert during scheduled break; reorder consumables |
| 5 | AGV | Battery cycle efficiency dropping 0.6%/week | Schedule battery swap; reroute heavy loads |
| 6 | Inspection station | Defect rate on left-rear quarter rising 1.4% over 3 days | Trace upstream to PaintBooth-2; adjust spray angle |
| 7 | Cross-asset | Energy spike correlated with humidity rise | Pre-cool booth before next shift; alert facilities |
| 8 | Line-level | Throughput dropping faster than any single asset's degradation | Identify bottleneck via twin-relationship graph; rebalance |

**Predictive vs. proactive — keep the distinction crisp in the demo:**

- **Predictive** = the model says *"this will likely fail in 48–96h"*.
- **Proactive** = the system *acts now* (opens WO, reroutes, reorders, schedules) so the failure never happens.

The twin's `predictedRisk` is predictive. The twin's `recommendedAction` plus the automated workflow is proactive.

---

## 9. Example Natural Language Questions

| # | Question | Tools called | Answer shape |
|---|---|---|---|
| 1 | "Which assets are most likely to fail in the next 7 days?" | `query_twins` (risk≥0.6) | Ranked table with score, factor, action |
| 2 | "Why is Line 3 running below target throughput?" | `query_twins(BIW-L3)`, `get_telemetry`, `vector_search` | Root-cause narrative |
| 3 | "Show me similar past incidents for WELD-A12." | `vector_search(events.embedding)` | 3–5 prior incidents with resolution time |
| 4 | "What maintenance action should we take now to avoid downtime on WELD-A12?" | `query_twins`, `vector_search(knowledge)` | Action + manual citation + downtime estimate |
| 5 | "Which vehicle batches may be impacted by the PaintBooth-2 anomaly?" | `query_twins`, `get_telemetry`, `production` aggregate | Batch IDs + VIN ranges + inspection rec |
| 6 | "Summarize last night's shift for BIW." | `events` aggregate, `query_twins` | Bullet summary with incident IDs |
| 7 | "What's our predicted unplanned downtime cost this week?" | `query_twins` aggregate × cost map | Dollar figure + breakdown by line |

Full scripted answers are in [`samples/chat_transcripts.md`](samples/chat_transcripts.md).

---

## 10. Example Alerts and Recommended Actions

| Alert kind | Trigger | Recommended action |
|---|---|---|
| `PREDICTED_BEARING_WEAR` | risk≥0.7, vibration slope sustained | Open PM work order, pre-stage parts |
| `PAINT_TEMP_DRIFT` | setpoint deviation >3°C for 10 min | Adjust setpoint, flag last 40 VINs |
| `CONVEYOR_OVERCURRENT_TREND` | start-current 1.4× baseline 3 days | Lube + ramp adjustment overnight |
| `INSPECTION_DEFECT_TREND` | 1.5σ rise over 4 hours | Trace upstream, adjust robot params |
| `AGV_BATTERY_FADE` | efficiency drop >2% in 30 days | Swap battery, recalibrate |
| `LINE_THROUGHPUT_DRIFT` | actual<plan by >5% for 2 hours | Identify bottleneck twin, rebalance |

---

## 11. Persona-Based Value

| Persona | Daily pain | What the twin gives them | Key UI |
|---|---|---|---|
| **Operations Manager (Maya)** | Doesn't know *why* a line slows | One 3D view shows the responsible asset highlighted; chatbot answers "why" in seconds | 3D shop floor, line scorecards |
| **Maintenance Lead (Diaz)** | Reacts to alarms; PM is calendar-based | Ranked risk list, condition-based PM, auto-pre-staged parts, similar past fixes | Risk inbox, twin detail |
| **Plant Executive (Chen)** | Trusts gut; can't see risk portfolio | Predicted downtime $, quality forecast, KPI trend | Exec dashboard |
| **Quality Engineer (Park)** | Detects defects after they ship | Upstream causal link from inspection to source asset | Defect→cause trace |
| **Technician (Lee)** | Walks the floor with paper sheets | Mobile twin page with telemetry, manual section, WO | Mobile twin |

---

## 12. UI Screens

1. **3D Shop Floor (landing)** — Three.js scene; each asset is a 3D model colored by risk; click to fly the camera and open the twin detail.
2. **Asset Twin Detail (side panel)** — header, live metric tiles, sparkline, predicted risk panel, recommended action, "Similar past incidents", "Relevant manual sections", chat panel scoped to this asset.
3. **Risk Inbox** — ranked list above a threshold with quick actions.
4. **Chat Panel** — natural language input, streaming answer with inline citations and action buttons.
5. **Executive Dashboard** — predicted downtime $ this week, open critical risks, quality forecast.
6. **Audit / Explainability** — every chatbot turn with tool calls, queries, and retrieved chunks.

---

## 13. Implementation Phases

### Phase 0 — Foundations (week 1–2)
- Provision Atlas cluster, Bedrock access, Voyage AI key.
- Define twin schema, create time-series collection, create vector indexes.
- Stand up the simulator (one line, 6 assets).

### Phase 1 — MVP (week 3–6)
- 3D shop floor + twin detail.
- Live telemetry + risk scoring via Atlas Trigger.
- Vector search over 50–100 manual chunks and 200 historical incidents.
- Chatbot with 5 canonical questions wired through Claude Sonnet 4.5.
- One predictive use case fully wired (welding robot vibration → bearing).

### Phase 2 — Pilot on a real line (week 7–14)
- Edge agent on one real line; calibrate units, dead-bands, sample rates.
- Add 2 more use cases (paint drift, conveyor current).
- CMMS write-back (Maximo / SAP PM) behind a feature flag.
- Role-based access; audit log; Bedrock Guardrails.
- First proper SageMaker model (vibration RUL) called from the Trigger via HTTPS.

### Phase 3 — Scale and harden (months 4–9)
- Roll out to full plant; multi-tenant for additional plants (one DB per plant or `plantId` field).
- Anomaly detection on every asset class.
- Quality trace (inspection→cause).
- Atlas Online Archive for telemetry older than 90 days.

### Phase 4 — Advanced (months 9+)
- AR overlay on tablets for technicians.
- Generative work-instruction summarization per WO.
- Closed-loop optimization (system tunes setpoints within safe envelopes).
- Federated learning across plants.

---

## 14. Alternative Tech Stack Options and Tradeoffs

| Layer | Preferred | Alternatives | When to switch |
|---|---|---|---|
| Operational + time series + vector store | **MongoDB Atlas (all three)** | Postgres + TimescaleDB + pgvector; DynamoDB + OpenSearch | Already standardized on Postgres; need extreme single-digit-ms KV |
| Embeddings | **Voyage `voyage-4-large`** | Cohere Embed v3, Amazon Titan v2, OpenAI text-embedding-3-large | Strict AWS-only procurement → Titan; multilingual-heavy → Cohere |
| LLM | **Bedrock Claude Sonnet 4.5** (global profile) | Bedrock Nova Pro, Llama 3.1 70B on Bedrock, Azure OpenAI | Cost pressure → Nova; on-prem → self-hosted Llama |
| Stream layer | **Atlas Change Streams + Triggers** | Kafka, EventBridge | Existing Kafka backbone; cross-cloud event mesh |
| Cold archive | **Atlas Online Archive** | S3 + Athena | Existing S3 lake; lakehouse strategy |
| App | **FastAPI (Python)** | Node.js + Express, Next.js | Existing JS stack |
| 3D UI | **Three.js** | Babylon.js, Unity WebGL | Need full game-engine-level visuals |

**Why this stack wins for the demo:**
- One database for documents, time-series, and vectors — fewer moving parts, faster to demo.
- Bedrock keeps data in AWS, no extra vendor contract for the LLM.
- `voyage-4-large` is consistently top-tier on retrieval benchmarks and cheap.

---

## 15. Key Talking Points

1. **"Your twin is a document, not a diagram."** Each asset is one MongoDB document that's always current.
2. **"One database, three jobs."** Operational state, time-series telemetry, and vector search all in MongoDB Atlas.
3. **"Predictive is half the story — proactive is the value."**
4. **"The chatbot is grounded, not guessing."** Every answer cites the asset ID, telemetry window, manual section, and prior incident.
5. **"Tribal knowledge becomes searchable."** Technician notes embedded with `voyage-4-large` surface exactly when needed.
6. **"Start with one line, scale to the plant."** Architecture is identical at MVP and at scale.
7. **"Bedrock + Atlas + Voyage = no LLM lock-in."** Swap the LLM without changing the data model.
8. **"Closed-loop, with human in the loop."** Every write action is confirmed and audited.

---

## 16. 12-Minute Demo Flow

See [`demo-flow.md`](demo-flow.md) for the full speaker script. Quick map:

| Min | Scene |
|---|---|
| 0:00–1:00 | Frame the problem (reactive → predictive → proactive) |
| 1:00–2:30 | 3D shop floor, twin concept |
| 2:30–4:00 | Predictive insight (vibration trend) |
| 4:00–5:30 | Vector search surfaces past incident + manual section |
| 5:30–7:30 | Chatbot — predictive query |
| 7:30–9:00 | Chatbot — proactive query with citations |
| 9:00–10:30 | One-click work order, closing the loop |
| 10:30–11:30 | Quality trace (defect → paint booth drift) |
| 11:30–12:00 | Executive dashboard, $1.8M saved |

---

## Appendix A — Bedrock Tool Schemas (Converse API)

```json
[
  {
    "toolSpec": {
      "name": "query_twins",
      "description": "Query the digital twin collection for assets matching filters.",
      "inputSchema": { "json": {
        "type": "object",
        "properties": {
          "line":   { "type": "string" },
          "type":   { "type": "string" },
          "riskGte":{ "type": "number" },
          "limit":  { "type": "integer", "default": 20 }
        }
      }}
    }
  },
  {
    "toolSpec": {
      "name": "get_telemetry",
      "description": "Aggregate telemetry for one asset over a window.",
      "inputSchema": { "json": {
        "type": "object",
        "required": ["assetId","window","metrics"],
        "properties": {
          "assetId": { "type": "string" },
          "window":  { "type": "string", "description": "ISO8601 duration, e.g. PT24H or P7D" },
          "metrics": { "type": "array", "items": { "type": "string" } },
          "agg":     { "type": "string", "enum": ["avg","max","min","p95"], "default": "avg" }
        }
      }}
    }
  },
  {
    "toolSpec": {
      "name": "vector_search",
      "description": "Semantic search over manuals, SOPs, notes, and past incidents.",
      "inputSchema": { "json": {
        "type": "object",
        "required": ["query"],
        "properties": {
          "query":     { "type": "string" },
          "k":         { "type": "integer", "default": 8 },
          "assetType": { "type": "string" },
          "source":    { "type": "string", "enum": ["manual","sop","note","incident"] }
        }
      }}
    }
  },
  {
    "toolSpec": {
      "name": "open_work_order",
      "description": "Create a work order. Requires user confirmation in the UI.",
      "inputSchema": { "json": {
        "type": "object",
        "required": ["assetId","action"],
        "properties": {
          "assetId":      { "type": "string" },
          "action":       { "type": "string" },
          "priority":     { "type": "string", "enum": ["low","medium","high","critical"] },
          "scheduledFor": { "type": "string", "format": "date-time" }
        }
      }}
    }
  }
]
```

## Appendix B — Cost Envelope (rough, monthly)

| Component | Assumption | Approx. cost (USD) |
|---|---|---|
| Atlas M30 (3 nodes) | 1 region, backups on | $1.5k |
| Atlas Vector Search storage | 200k chunks × 1024 dim | included in M30 |
| Bedrock (Claude Sonnet 4.5, global profile) | 200k chat queries | $1.5k–$3k |
| Voyage AI embeddings | 2M chunks + 200k queries | $0.2k–$0.4k |
| Compute (FastAPI on Fargate or EC2) | small instance | $0.1k |
| **Total (MVP)** | | **~$3.5k / month** |

Scale to a full plant typically lands at $10–20k/month — small next to the downtime saved.

---

## How to Run the App

See [`app/README.md`](app/README.md). Quick start:

```bash
cd app
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in MONGODB_URI, VOYAGE_API_KEY, AWS creds
python seed.py         # load twins, knowledge, historical incidents
python embedder.py     # embed knowledge with voyage-4-large
python simulator.py &  # start telemetry simulator (background)
uvicorn app:app --reload --port 8000
# open http://localhost:8000
```
