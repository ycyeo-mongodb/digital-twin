# Leafy Digital Twin — App

A runnable demo of the architecture described in [`../README.md`](../README.md).

**Stack:**

- MongoDB Atlas (twins, time-series telemetry, vector search, change streams)
- FastAPI backend
- Three.js 3D shop floor
- **MongoDB AI Gateway** (`https://ai.mongodb.com/v1/embeddings`) for `voyage-4-large` embeddings — no separate Voyage account
- **Amazon Bedrock** Claude Sonnet 4.5 — invoked through a team **API Gateway → Lambda** (`digital_twin_llm`) so the FastAPI process carries **no AWS credentials**

---

## 1. Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.10+ | Tested on 3.11 – 3.14. |
| MongoDB Atlas cluster | M10+ (Vector Search requires a dedicated tier). Replica set is automatic on Atlas, which is required for Change Streams. |
| MongoDB AI Gateway key | Bearer token for `https://ai.mongodb.com/v1/embeddings`. The Lambda + API Gateway already exist for Bedrock — you do **not** need your own AWS account or Voyage account. |

---

## 2. Setup

```bash
cd app
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env and fill in:
#   MONGODB_URI       (mongodb+srv://...)
#   MONGODB_AI_KEY    (bearer token for ai.mongodb.com)
# BEDROCK_API_URL and BEDROCK_MODEL_ID already point at the team's API Gateway,
# which has its own Bedrock execution role behind it — no AWS keys go in .env.
```

---

## 3. Create Atlas Vector Search indexes (one-time)

In the **Atlas UI** → your cluster → **Atlas Search** → **Create Search Index** → **JSON Editor** → pick database `leafy_factory`.

### Index 1 — `kb_vec` on collection `knowledge`

```json
{
  "fields": [
    { "type": "vector",  "path": "vector", "numDimensions": 1024, "similarity": "cosine" },
    { "type": "filter",  "path": "assetTypes" },
    { "type": "filter",  "path": "source" }
  ]
}
```

### Index 2 — `evt_vec` on collection `events`

```json
{
  "fields": [
    { "type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine" }
  ]
}
```

Wait until both indexes show **Active**.

---

## 4. Seed and embed

```bash
python seed.py        # loads twins, events, knowledge, work_orders, production
python embedder.py    # embeds knowledge + event summaries with voyage-4-large
```

---

## 5. Run

In three terminals (or with a process manager of your choice):

```bash
# 1) The telemetry simulator — writes to telemetry_ts and updates twins
python simulator.py

# 2) The FastAPI app
uvicorn app:app --reload --port 8000

# 3) Open the UI
open http://localhost:8000
```

The 3D shop floor will render six animated assets — clicking any of them opens a side panel with live metrics, predicted risk, recommended action, recent events, and an "Open work order" button.

The chat panel calls Bedrock Claude Sonnet 4.5; try the suggestion chips first to confirm tool-use works end-to-end.

---

## 6. What you should see

- **Within ~30 seconds of starting the simulator:** `WELD-A12` will tick from `low` → `medium` → `high` as vibration drifts up.
- **Within ~2–3 minutes:** `CONV-C3` motor current climbs and the conveyor trips (`errorCode: E-OL-201`), color flips to **critical** red, an event is inserted, and the chatbot can now find it via the `query_twins` tool.
- **Paint booth drift** is slower; you'll see `defect_rate_15m` on `INSP-S5` climb alongside it.
- **AGV-12** drives around its waypoint loop in the Logistics zone.

If you want to reset the demo, run:

```python
# in a Python REPL
from db import twins, telemetry_ts, events, work_orders
telemetry_ts().drop()
events().delete_many({"kind": "predicted_failure"})
events().delete_many({"kind": "fault"})
work_orders().delete_many({"createdBy": "system:chatbot"})
# then re-run seed.py to restore baseline state
```

---

## 7. Architecture map (where each file plugs in)

```
                ┌──────────────────────────────────────────┐
                │             Browser (Three.js)            │
                │  static/three-scene.js  static/app.js     │
                │  templates/index.html   static/style.css  │
                └────────────────────┬─────────────────────┘
                                     │ /api/* + /api/stream (SSE)
                                     ▼
                       ┌──────────────────────────┐
                       │     FastAPI (app.py)      │
                       │   - no AWS creds          │
                       │   - no Voyage creds       │
                       └──┬───────────┬──────┬─────┘
                          │           │      │
                  chat.py │           │      │ embeddings.py
                          ▼           ▼      ▼
            ┌─────────────────────┐  Atlas   ┌──────────────────────┐
            │ API Gateway (HTTP)   │         │ MongoDB AI Gateway    │
            │ kllxjgmeg3.execute-  │  ─ twins│ ai.mongodb.com/v1/    │
            │ api...amazonaws.com  │  ─ ts   │     embeddings         │
            │ POST /digital_twin_  │  ─ events                       │
            │      llm             │  ─ knowledge                    │
            └──────────┬──────────┘  ─ work_orders                   │
                       │             ─ chat_audit                    │
                       ▼             ─ production       voyage-4-large
            Lambda: digital_twin_llm                                 │
            role: AmazonBedrockExecution-                            │
            RoleForLambda_30d2tnpr                                   │
                       │                                              │
                       ▼                                              │
            Amazon Bedrock Converse                                   │
            global.anthropic.claude-                                  │
            sonnet-4-5-20250929-v1:0                                  │
                                                                      │
            simulator.py ─────────────────────────────────────────────┘
            (writes telemetry, updates twins, re-scores risk)
```

---

## 8. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `change stream ... not supported` log line | Cluster is standalone, not a replica set | Use Atlas (always a replica set) or `mongod --replSet` |
| Chatbot returns 500 with `BedrockProxyError` | Lambda was redeployed badly, or API Gateway route deleted | Re-run the Lambda deploy script (see ops notes) or test the endpoint directly with `curl` |
| Chatbot answers but never cites manuals | Vector index not created or not active | Atlas UI → Search → confirm `kb_vec` is **Active** |
| Embedder dies with 401 `{"detail":"Unauthorized"}` | `MONGODB_AI_KEY` missing or wrong | Set the bearer token from your MongoDB AI Gateway account in `.env` |
| 3D scene blank | Browser blocked unpkg.com (CDN) | Run an offline copy, or replace the importmap with vendored Three.js |
| Simulator log shows `tick error: ...` repeatedly | Atlas writes blocked by IP allowlist | Atlas → Network Access → add your IP |

---

## 9. Tearing down

The `telemetry_ts` collection has a **90-day TTL** so it self-cleans. To stop spending money:

- Pause the simulator.
- Lower the Atlas tier (or pause the cluster) when not demoing.
- Delete the vector indexes if you want zero idle cost on Atlas Search.
