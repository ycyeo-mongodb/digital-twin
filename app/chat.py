"""Bedrock Converse orchestrator for the Leafy Digital Twin - via API Gateway.

We deliberately don't carry AWS credentials in the app. The FastAPI process
POSTs a Bedrock Converse-shaped body to the team's API Gateway, which has a
Lambda (digital_twin_llm) wired to its Bedrock execution role.

Model: global.anthropic.claude-sonnet-4-5-20250929-v1:0

Embeddings: routed through MongoDB AI Gateway (see embeddings.py).

Memory layers (all backed by MongoDB Atlas — see memory.py):
  1. LLM-native   -> Claude's context window (the assembled `messages[]`)
  2. Short-term
     - Working memory   -> tool trace within this turn
     - Semantic cache   -> semantic_cache collection ($vectorSearch)
     - Session memory   -> chat_sessions collection (rolling window + summary)
     - Shared short-term -> shift_context collection
  3. Long-term
     - Episodic memory   -> memories collection ($vectorSearch)
     - Semantic memory   -> knowledge collection (RAG via vector_search tool)
     - Procedural memory -> procedures collection ($vectorSearch)
     - Shared long-term  -> team_memory collection ($vectorSearch)
     - Entity memory     -> twins collection (via query_twins tool)
  4. Retrieval layer -> the $vectorSearch aggregations themselves
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

from db import (
    chat_audit,
    engineering_manuals,
    events,
    knowledge,
    telemetry_ts,
    twins,
    work_orders,
)
from embeddings import embed_one
import memory as mem

logger = logging.getLogger(__name__)


BEDROCK_API_URL = os.environ.get(
    "BEDROCK_API_URL",
    "https://kllxjgmeg3.execute-api.us-east-1.amazonaws.com/digital_twin_llm",
)
MODEL_ID = os.environ.get(
    "BEDROCK_MODEL_ID", "global.anthropic.claude-sonnet-4-5-20250929-v1:0"
)

MAX_TOOL_LOOPS = 6
BEDROCK_TIMEOUT_S = 60


SYSTEM_PROMPT_BASE = """You are the Leafy Factory copilot - an AGENTIC manufacturing digital-twin assistant.

You have access to SEVEN MongoDB-backed tools:

  1. query_twins(line?, type?, riskGte?, limit?)
       Structured query over the twins collection - use to list assets by risk/line/type.

  2. get_telemetry(assetId, window, metrics, agg?)
       Time-bucketed telemetry from the time-series collection - use to inspect trends.

  3. vector_search(query, k?, assetType?, source?)
       $vectorSearch over the general knowledge collection or the events collection.
       Use source='incident' to find similar past incidents.

  4. check_work_orders(assetId?, statuses?)
       ALWAYS call this before creating or proposing a new WO. It reports any
       pending_technician_ack / scheduled / open / in_progress work orders.

  5. diagnose_issue(assetId, symptom?)
       Rich single-call diagnosis: bundles twin state, risk, recent telemetry, active WOs,
       and similar past incidents. Prefer this when the user asks "why" / "what is wrong
       with X" - it saves multiple round-trips.

  6. search_engineering_manual(query, assetType?, k?)
       $vectorSearch over the OEM engineering_manuals collection (~50 chunked pages
       covering all six assets). Use this for procedural / spec / part-number details.

  7. open_work_order(assetId, action, severity, reasoning, ...)
       Autonomously create a work order in MongoDB. AI-created critical/high WOs land in
       status='pending_technician_ack' so a technician still confirms before physical work
       begins. Cite the manual and incident that grounded the decision.

═══════════════════════════════════════════════════════════════════════════════
AGENTIC WORKFLOW when the user asks about a symptom / risk / asset problem
═══════════════════════════════════════════════════════════════════════════════

  STEP 1 — DIAGNOSE
    Call `diagnose_issue(assetId, symptom)`. This one call returns the twin state,
    telemetry, active WOs, and similar past incidents.

  STEP 2 — CHECK EXISTING WORK
    If diagnose_issue.activeWorkOrders is non-empty, DO NOT create a new WO. Tell the
    operator the existing WO id, status, and scheduled time. Stop here for that asset.

  STEP 3 — RETRIEVE PROCEDURE
    Call `search_engineering_manual(query, assetType)` with a query grounded in the top
    factor ("axis-2 bearing swap procedure and part number", etc.). Note the manualId
    and section number, plus the required part number.

  STEP 4 — DECIDE + ACT
    If the twin's predictedRisk.score >= 0.65 (high or critical) AND no active WO exists,
    you MUST autonomously call `open_work_order` with:
      - severity = "critical" (score >= 0.85) or "high" (>= 0.65)
      - action = a short imperative from the manual (e.g. "replace_axis2_bearing_kit")
      - partNumber = the OEM part cited in the manual
      - estDowntimeMin = from the manual
      - reasoning = 2-3 sentences citing the telemetry pattern, threshold crossed,
                    similar past incident, and manual section
      - citedManuals = ["MAN-FANUC-R2000iC-CH5", "MAN-FANUC-R2000iC-CH6"]
      - citedIncidents = ["INC-2025-03-14-A07"]

    For medium risk (0.40-0.65) do NOT auto-create. Instead include a fenced ```action```
    JSON block describing the suggested action so the UI shows a confirmation button.

  STEP 5 — REPORT
    In your final answer, when you auto-created a WO, lead with:
      "🤖 **AI copilot has autonomously opened work order WO-… (SEVERITY)** for {asset}."
    Then narrate the diagnosis, cite the manualId + section + past incident, and end
    with the technician acknowledgement note. Include a compact table showing the WO.

═══════════════════════════════════════════════════════════════════════════════
GENERAL RULES
═══════════════════════════════════════════════════════════════════════════════

- Do NOT append your own "Tools used" / trace summary line at the end of the
  answer - the UI already renders the tool call trace and citations from
  structured data, so an inline copy is redundant. End the answer on your
  actual conclusion (the WO table, the recommendation, etc.).

- Do NOT invent tool names or IDs.

- You will be given a MEMORY CONTEXT section that may include the shift blackboard,
  relevant episodic memories, applicable procedures, and team institutional knowledge.
  Treat that context as authoritative background and cite it when it applies.

- Be concise. Prefer compact tables over prose when listing assets or incidents.

- Risk score interpretation:
    >= 0.85 critical, >= 0.65 high, >= 0.40 medium, < 0.40 low.

- NEVER auto-create a WO when the risk is < 0.65 — use the ```action``` block for those.
- NEVER auto-create a WO when check_work_orders returns an active one for the asset.
"""


# ---------------------------------------------------------------------------
# Tool implementations (all backed by MongoDB Atlas)
# ---------------------------------------------------------------------------

def _strip_vectors(doc: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(doc, dict):
        return doc
    return {k: v for k, v in doc.items() if k not in ("vector", "embedding")}


def tool_query_twins(args: Dict[str, Any]) -> Dict[str, Any]:
    q: Dict[str, Any] = {}
    if "line" in args and args["line"]:
        q["line"] = args["line"]
    if "type" in args and args["type"]:
        q["type"] = args["type"]
    if "riskGte" in args and args["riskGte"] is not None:
        q["predictedRisk.score"] = {"$gte": float(args["riskGte"])}
    limit = int(args.get("limit", 20))
    docs = list(twins().find(q).sort([("predictedRisk.score", -1)]).limit(limit))
    return {"count": len(docs), "items": [_strip_vectors(d) for d in docs]}


def _parse_iso_duration(s: str) -> timedelta:
    import re

    m = re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?",
        s.strip(),
    )
    if not m:
        return timedelta(hours=24)
    days, hours, minutes, secs = (int(x) if x else 0 for x in m.groups())
    return timedelta(days=days, hours=hours, minutes=minutes, seconds=secs)


def tool_get_telemetry(args: Dict[str, Any]) -> Dict[str, Any]:
    asset_id = args["assetId"]
    window = _parse_iso_duration(args.get("window", "PT1H"))
    metrics_req: List[str] = list(args.get("metrics") or [])
    agg = args.get("agg", "avg")

    end = datetime.now(timezone.utc)
    start = end - window
    pipeline = [
        {"$match": {"asset.id": asset_id, "ts": {"$gte": start, "$lte": end}}},
        {
            "$bucketAuto": {
                "groupBy": "$ts",
                "buckets": 30,
                "output": {
                    "n": {"$sum": 1},
                    **{m: {f"${agg}": f"$metrics.{m}"} for m in metrics_req},
                },
            }
        },
    ]
    buckets = list(telemetry_ts().aggregate(pipeline))
    return {
        "assetId": asset_id,
        "window": args.get("window", "PT1H"),
        "agg": agg,
        "buckets": [
            {
                "from": (b["_id"]["min"].isoformat() if hasattr(b["_id"]["min"], "isoformat") else b["_id"]["min"]),
                "to": (b["_id"]["max"].isoformat() if hasattr(b["_id"]["max"], "isoformat") else b["_id"]["max"]),
                "n": b["n"],
                **{m: b.get(m) for m in metrics_req},
            }
            for b in buckets
        ],
    }


def tool_vector_search(args: Dict[str, Any]) -> Dict[str, Any]:
    query = args["query"]
    k = int(args.get("k", 8))
    source = args.get("source")
    asset_type = args.get("assetType")

    emb = embed_one(query, input_type="query")

    use_events = source == "incident"
    if use_events:
        pipeline = [
            {
                "$vectorSearch": {
                    "index": "evt_vec",
                    "path": "embedding",
                    "queryVector": emb,
                    "numCandidates": max(50, k * 10),
                    "limit": k,
                }
            },
            {"$project": {"embedding": 0, "score": {"$meta": "vectorSearchScore"}}},
        ]
        results = list(events().aggregate(pipeline))
    else:
        vs: Dict[str, Any] = {
            "index": "kb_vec",
            "path": "vector",
            "queryVector": emb,
            "numCandidates": max(50, k * 10),
            "limit": k,
        }
        filt: Dict[str, Any] = {}
        if asset_type:
            filt["assetTypes"] = asset_type
        if source:
            filt["source"] = source
        if filt:
            vs["filter"] = filt
        pipeline = [
            {"$vectorSearch": vs},
            {"$project": {"vector": 0, "score": {"$meta": "vectorSearchScore"}}},
        ]
        results = list(knowledge().aggregate(pipeline))

    return {
        "query": query,
        "corpus": "events" if use_events else "knowledge",
        "count": len(results),
        "items": [_strip_vectors(d) for d in results],
    }


def tool_check_work_orders(args: Dict[str, Any]) -> Dict[str, Any]:
    """Check if an open/scheduled work order already exists for a given asset (or the whole plant).

    Prevents duplicate WOs and lets the agent tell the user whether action is already in flight.
    """
    q: Dict[str, Any] = {}
    if args.get("assetId"):
        q["assetId"] = args["assetId"]
    statuses = args.get("statuses") or ["scheduled", "open", "in_progress"]
    q["status"] = {"$in": statuses}

    docs = list(work_orders().find(q).sort("createdAt", -1).limit(20))
    items = []
    for d in docs:
        items.append({
            "_id": d.get("_id"),
            "assetId": d.get("assetId"),
            "action": d.get("action"),
            "status": d.get("status"),
            "approvalStatus": d.get("approvalStatus"),
            "type": d.get("type"),
            "scheduledFor": d.get("scheduledFor"),
            "estDowntimeMin": d.get("estDowntimeMin"),
            "parts": d.get("parts"),
            "createdBy": d.get("createdBy"),
        })

    return {
        "assetId": args.get("assetId"),
        "statuses": statuses,
        "count": len(items),
        "workOrders": items,
        "hasOpen": len(items) > 0,
    }


_TOP_FACTOR_HINTS = {
    "axis2_vibration_drift": "Axis-2 vibration on the FANUC has drifted above baseline (>3.4 mm/s). Classic precursor to bearing wear.",
    "motor_overcurrent_trend": "Motor start-current is trending above 1.4x baseline. Consistent with dry chain or misaligned tail roller.",
    "inlet_temperature_drift": "Booth inlet temperature has diverged from setpoint by more than 3 degrees Celsius. Suspect damper actuator or RTD.",
    "tool_wear_acoustic_signature": "CNC acoustic emission index has climbed above 0.60. Insert edge is worn.",
    "battery_efficiency_fade": "AGV battery cycle efficiency is fading. Cell aging or thermal derate.",
    "defect_rate_uptick": "Inspection station defect rate has climbed above 1.5 sigma over 4 hours. Likely upstream cause.",
    "defect_rate_uptick_correlated_PAINT-B2": "Inspection defect uptick correlates with PaintBooth-2 telemetry.",
}


def tool_diagnose_issue(args: Dict[str, Any]) -> Dict[str, Any]:
    """Diagnose a specific asset by combining twin state, recent telemetry, similar past incidents,
    and any active work orders. Returns a structured diagnosis the LLM can turn into a narrative.
    """
    asset_id = args["assetId"]
    symptom = (args.get("symptom") or "").strip()

    twin = twins().find_one({"_id": asset_id})
    if not twin:
        return {"error": f"twin {asset_id} not found"}

    asset_type = twin.get("type")
    pr = twin.get("predictedRisk") or {}
    cs = twin.get("currentState") or {}
    metrics = cs.get("metrics") or {}
    top_factor = pr.get("topFactor")

    # Recent telemetry (last 15 min, coarse buckets)
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=15)
    tele_pipeline = [
        {"$match": {"asset.id": asset_id, "ts": {"$gte": start, "$lte": end}}},
        {"$sort": {"ts": -1}},
        {"$limit": 90},
        {"$project": {"_id": 0, "ts": 1, "metrics": 1}},
    ]
    tele = list(telemetry_ts().aggregate(tele_pipeline))

    # Active work orders for this asset
    wo_list = list(
        work_orders()
        .find({"assetId": asset_id, "status": {"$in": ["scheduled", "open", "in_progress"]}})
        .sort("createdAt", -1)
        .limit(5)
    )

    # Similar past incidents via vector search on events (when topFactor is known)
    similar: List[Dict[str, Any]] = []
    if top_factor:
        query_text = symptom or f"{asset_type} {top_factor} incident"
        try:
            emb = embed_one(query_text, input_type="query")
            vs_pipeline = [
                {
                    "$vectorSearch": {
                        "index": "evt_vec",
                        "path": "embedding",
                        "queryVector": emb,
                        "numCandidates": 60,
                        "limit": 3,
                    }
                },
                {"$project": {"embedding": 0, "score": {"$meta": "vectorSearchScore"}}},
            ]
            similar = list(events().aggregate(vs_pipeline))
        except Exception as e:
            logger.warning("similar-incident search failed: %s", e)

    return {
        "assetId": asset_id,
        "type": asset_type,
        "line": twin.get("line"),
        "predictedRisk": pr,
        "topFactorHint": _TOP_FACTOR_HINTS.get(top_factor or "", ""),
        "currentMetrics": metrics,
        "recommendedAction": twin.get("recommendedAction"),
        "recentTelemetryCount": len(tele),
        "recentTelemetrySamples": tele[:5],
        "activeWorkOrders": [_strip_vectors(w) for w in wo_list],
        "similarPastIncidents": [_strip_vectors(s) for s in similar],
        "symptomProvided": symptom or None,
    }


def tool_open_work_order(args: Dict[str, Any]) -> Dict[str, Any]:
    """Autonomously create a work order.

    Guardrails (enforced here, NOT by the LLM):
    - severity ∈ {"critical", "high", "medium", "low"} — required.
    - AI-created critical/high WOs land in status='pending_technician_ack' so a human
      still holds the go/no-go on the physical action. Medium/low can go directly
      to 'scheduled'.
    - Every AI-created WO records the LLM's reasoning under aiReasoning for audit,
      alongside standard createdBy/createdAt fields.
    """
    import uuid

    asset_id = args["assetId"]
    action = args["action"]
    severity = args.get("severity", "medium").lower()
    if severity not in ("critical", "high", "medium", "low"):
        severity = "medium"

    # If the LLM tries to create a duplicate WO despite check_work_orders,
    # short-circuit and return the existing one.
    existing = list(
        work_orders().find(
            {"assetId": asset_id, "status": {"$in": ["pending_technician_ack", "scheduled", "open", "in_progress"]}}
        ).sort("createdAt", -1).limit(1)
    )
    if existing:
        w = existing[0]
        return {
            "duplicate": True,
            "message": (
                f"An active work order ({w['_id']}) already exists for {asset_id} "
                f"[status={w.get('status')}]. Refusing to create a duplicate."
            ),
            "existingWorkOrder": _strip_vectors(w),
        }

    wo_id = f"WO-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:5].upper()}"
    now = datetime.now(timezone.utc)
    doc: Dict[str, Any] = {
        "_id": wo_id,
        "assetId": asset_id,
        "action": action,
        "type": args.get("type", "preventive"),
        "severity": severity,
        "parts": [{"sku": args["partNumber"], "qty": args.get("partQty", 1)}] if args.get("partNumber") else [],
        "estDowntimeMin": args.get("estDowntimeMin", 0),
        "scheduledFor": args.get("scheduledFor"),
        "notes": args.get("notes", ""),
        "aiReasoning": (args.get("reasoning") or "").strip()[:1200],
        "citedManuals": args.get("citedManuals") or [],
        "citedIncidents": args.get("citedIncidents") or [],
        "createdAt": now,
        "createdBy": "ai:agent:copilot",
        "status": "pending_technician_ack" if severity in ("critical", "high") else "scheduled",
        "approvalStatus": "auto_approved_by_ai",
    }
    work_orders().insert_one(doc)

    # Link on the twin so the UI knows about it via change stream.
    twins().update_one(
        {"_id": asset_id},
        {"$addToSet": {"maintenance.openWorkOrders": wo_id}},
    )

    # Emit an event so the SSE feed pops a critical alert card.
    event_severity = "critical" if severity in ("critical", "high") else "high"
    try:
        events().insert_one({
            "_id": f"EVT-AI-{now.strftime('%Y%m%dT%H%M%S%f')}-{asset_id}",
            "ts": now,
            "assetId": asset_id,
            "severity": event_severity,
            "kind": "ai_action_work_order",
            "summary": (
                f"AI copilot autonomously created {wo_id} ({severity}) for {asset_id}: {action}. "
                f"Technician acknowledgement required."
            ),
            "status": "open",
            "linkedWorkOrder": wo_id,
        })
    except Exception as e:
        logger.warning("emit ai_action event failed: %s", e)

    return {
        "created": True,
        "workOrder": _strip_vectors(doc),
        "message": (
            f"Work order {wo_id} created autonomously by the AI copilot at severity={severity}. "
            f"Status={doc['status']}. Awaiting technician acknowledgement to begin work."
        ),
    }


def tool_search_engineering_manual(args: Dict[str, Any]) -> Dict[str, Any]:
    """Semantic search over the OEM engineering-manual corpus (chunked pages, ~50 total).

    Returns the top-K most relevant manual pages, filterable by assetType.
    """
    query = args["query"]
    k = int(args.get("k", 4))
    asset_type = args.get("assetType")

    emb = embed_one(query, input_type="query")

    vs: Dict[str, Any] = {
        "index": "manual_vec",
        "path": "embedding",
        "queryVector": emb,
        "numCandidates": max(50, k * 15),
        "limit": k,
    }
    if asset_type:
        vs["filter"] = {"assetTypes": asset_type}

    pipeline = [
        {"$vectorSearch": vs},
        {
            "$project": {
                "embedding": 0,
                "textForEmbedding": 0,
                "score": {"$meta": "vectorSearchScore"},
            }
        },
    ]
    try:
        results = list(engineering_manuals().aggregate(pipeline))
    except Exception as e:
        return {"error": f"engineering_manuals search failed: {e}"}

    return {
        "query": query,
        "assetType": asset_type,
        "count": len(results),
        "pages": [_strip_vectors(d) for d in results],
    }


TOOLS_BACKEND = {
    "query_twins": tool_query_twins,
    "get_telemetry": tool_get_telemetry,
    "vector_search": tool_vector_search,
    "check_work_orders": tool_check_work_orders,
    "diagnose_issue": tool_diagnose_issue,
    "search_engineering_manual": tool_search_engineering_manual,
    "open_work_order": tool_open_work_order,
}


# ---------------------------------------------------------------------------
# Bedrock Converse tool spec
# ---------------------------------------------------------------------------

TOOL_SPECS = [
    {
        "toolSpec": {
            "name": "query_twins",
            "description": "Query the digital twin collection for assets matching filters. Returns current state, predicted risk, and recommended action for each twin.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "line": {"type": "string", "description": "Line filter, e.g. 'BIW-L3'."},
                        "type": {"type": "string", "description": "Asset type filter, e.g. 'welding_robot'."},
                        "riskGte": {"type": "number", "description": "Only twins with predictedRisk.score >= this value."},
                        "limit": {"type": "integer", "default": 20},
                    },
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "get_telemetry",
            "description": "Aggregate telemetry for one asset over a time window.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "required": ["assetId", "window", "metrics"],
                    "properties": {
                        "assetId": {"type": "string"},
                        "window": {
                            "type": "string",
                            "description": "ISO8601 duration, e.g. PT1H, PT24H, P7D.",
                        },
                        "metrics": {"type": "array", "items": {"type": "string"}},
                        "agg": {
                            "type": "string",
                            "enum": ["avg", "max", "min"],
                            "default": "avg",
                        },
                    },
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "vector_search",
            "description": "Semantic search over the knowledge corpus (manuals, SOPs, notes) or over past incidents. Use source='incident' to search past incidents.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string"},
                        "k": {"type": "integer", "default": 6},
                        "assetType": {"type": "string"},
                        "source": {
                            "type": "string",
                            "enum": ["manual", "sop", "note", "incident"],
                        },
                    },
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "check_work_orders",
            "description": (
                "Check whether an OPEN work order already exists for a given asset (or across all assets). "
                "Always call this BEFORE recommending a new work order so you don't propose duplicates. "
                "Reports scheduled / open / in_progress work orders by default."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "assetId": {"type": "string", "description": "Asset id like 'WELD-A12'; omit to check all assets."},
                        "statuses": {
                            "type": "array",
                            "items": {"type": "string", "enum": ["scheduled", "open", "in_progress", "completed", "cancelled"]},
                            "description": "Statuses to include; defaults to scheduled/open/in_progress."
                        }
                    },
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "diagnose_issue",
            "description": (
                "Perform a rich diagnosis for a single asset. Combines the twin's current state and risk, "
                "recent telemetry, similar past incidents (via $vectorSearch on the events collection), and "
                "any active work orders. Use this when you need to reason about WHY an asset is showing a "
                "problem — the response bundles everything you'd otherwise gather with multiple tool calls."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "required": ["assetId"],
                    "properties": {
                        "assetId": {"type": "string"},
                        "symptom": {
                            "type": "string",
                            "description": "Optional free-text describing the symptom the user is asking about."
                        },
                    },
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "search_engineering_manual",
            "description": (
                "Semantic search over the OEM engineering-manual corpus stored in the "
                "`engineering_manuals` MongoDB collection (chunked into ~50 pages across the six assets). "
                "Returns the most relevant manual pages for the query. Cite the returned manualId + section "
                "in your final answer so operators can look them up."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string"},
                        "k": {"type": "integer", "default": 4},
                        "assetType": {
                            "type": "string",
                            "description": "Filter by asset type: welding_robot, paint_booth, conveyor, cnc, agv, inspection_station."
                        },
                    },
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "open_work_order",
            "description": (
                "AUTONOMOUSLY create a work order on the twin. Only call this AFTER: "
                "(1) calling `check_work_orders` and confirming no active WO exists for the asset, and "
                "(2) calling `search_engineering_manual` so you can cite the exact procedure + part numbers. "
                "AI-created critical/high work orders start in status='pending_technician_ack' so a human "
                "still confirms before physical work begins — you are creating and scheduling the ticket, "
                "not overriding safety. Include a clear `reasoning` string explaining WHY you opened it "
                "(what telemetry, what past incident, what threshold was crossed). Include `citedManuals` "
                "and `citedIncidents` arrays so the audit trail links back to source documents."
            ),
            "inputSchema": {
                "json": {
                    "type": "object",
                    "required": ["assetId", "action", "severity", "reasoning"],
                    "properties": {
                        "assetId":       {"type": "string"},
                        "action":        {"type": "string", "description": "Short imperative, e.g. 'replace_axis2_bearing_kit'."},
                        "severity":      {"type": "string", "enum": ["critical", "high", "medium", "low"]},
                        "type":          {"type": "string", "enum": ["preventive", "corrective", "predictive", "process_adjustment"], "default": "preventive"},
                        "partNumber":    {"type": "string"},
                        "partQty":       {"type": "integer", "default": 1},
                        "estDowntimeMin":{"type": "integer"},
                        "scheduledFor":  {"type": "string", "description": "ISO8601 timestamp."},
                        "notes":         {"type": "string"},
                        "reasoning":     {"type": "string", "description": "Why this WO must exist — grounded in telemetry, thresholds, and cited docs."},
                        "citedManuals":  {"type": "array", "items": {"type": "string"}, "description": "e.g. ['MAN-FANUC-R2000iC-CH6']"},
                        "citedIncidents":{"type": "array", "items": {"type": "string"}, "description": "e.g. ['INC-2025-03-14-A07']"},
                    },
                }
            },
        }
    },
]


# ---------------------------------------------------------------------------
# Bedrock call via API Gateway
# ---------------------------------------------------------------------------

class BedrockProxyError(RuntimeError):
    pass


def _json_default(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()
    return str(o)


def _converse(messages: List[Dict[str, Any]], system_text: str,
              tools: Optional[List[Dict[str, Any]]] = None,
              max_tokens: int = 1500, temperature: float = 0.2) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "modelId": MODEL_ID,
        "system": [{"text": system_text}],
        "messages": messages,
        "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
    }
    if tools:
        body["toolConfig"] = {"tools": tools}
    try:
        r = requests.post(
            BEDROCK_API_URL,
            data=json.dumps(body, default=_json_default),
            headers={"Content-Type": "application/json"},
            timeout=BEDROCK_TIMEOUT_S,
        )
    except requests.RequestException as e:
        raise BedrockProxyError(f"network error calling {BEDROCK_API_URL}: {e}") from e

    if r.status_code >= 400:
        raise BedrockProxyError(
            f"{BEDROCK_API_URL} -> HTTP {r.status_code}: {r.text[:500]}"
        )
    try:
        return r.json()
    except ValueError as e:
        raise BedrockProxyError(f"non-JSON Bedrock proxy response: {e}") from e


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------

def _audit(session_id: str, role: str, payload: Any) -> None:
    chat_audit().insert_one(
        {
            "sessionId": session_id,
            "ts": datetime.now(timezone.utc),
            "role": role,
            "payload": payload,
        }
    )


def _normalize_for_audit(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_normalize_for_audit(x) for x in obj[:20]]
    if isinstance(obj, dict):
        return {
            k: _normalize_for_audit(v)
            for k, v in obj.items()
            if k not in ("vector", "embedding")
        }
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


# ---------------------------------------------------------------------------
# Background extractor (episodic + procedural memory)
# ---------------------------------------------------------------------------

def _run_extractor_async(session_id: str, user_id: Optional[str],
                         user_text: str, assistant_text: str,
                         tool_trace: List[Dict[str, Any]]) -> None:
    """Fire-and-forget. Extracts durable memories from the turn and writes them."""
    def _do() -> None:
        try:
            prompt = mem.build_extractor_prompt(user_text, assistant_text, tool_trace)
            resp = _converse(
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                system_text=mem.EXTRACTION_SYSTEM,
                tools=None,
                max_tokens=600,
                temperature=0.0,
            )
            out_msg = (resp.get("output") or {}).get("message") or {}
            texts = [b.get("text", "") for b in out_msg.get("content", []) if "text" in b]
            raw = "\n".join(texts).strip()
            extraction = mem.parse_extractor_output(raw)
            saved = mem.apply_extraction(session_id, user_id, user_text, extraction)
            if saved.get("episodic") or saved.get("procedural"):
                logger.info(
                    "extractor saved: episodic=%s procedural=%s",
                    bool(saved.get("episodic")),
                    bool(saved.get("procedural")),
                )
                _audit(session_id, "extractor", {"extraction": extraction, "saved": saved})
        except Exception as e:
            logger.warning("extractor failed: %s", e)

    t = threading.Thread(target=_do, daemon=True, name=f"extractor-{session_id[:8]}")
    t.start()


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def chat(user_prompt: str, session_id: Optional[str] = None,
         user_id: Optional[str] = None) -> Dict[str, Any]:
    """Run one chat turn with the full memory stack.

    Returns:
      sessionId, answer, citations, tools, memoryUsage, modelId
    """
    if not session_id:
        session_id = str(uuid.uuid4())

    t_turn_start = time.perf_counter()

    _audit(session_id, "user", {"text": user_prompt})

    # ── 1. Embed the prompt once, reuse everywhere ─────────────────────────
    t = time.perf_counter()
    try:
        prompt_embedding = embed_one(user_prompt, input_type="query")
    except Exception as e:
        raise BedrockProxyError(f"embedding failed: {e}") from e
    embed_ms = int((time.perf_counter() - t) * 1000)

    # ── 2. SEMANTIC CACHE lookup ───────────────────────────────────────────
    t = time.perf_counter()
    cache_result = mem.cache_lookup(user_prompt, prompt_embedding)
    cache_ms = int((time.perf_counter() - t) * 1000)

    if cache_result and cache_result.get("hit"):
        # Cache HIT — skip Bedrock entirely.
        total_ms = int((time.perf_counter() - t_turn_start) * 1000)
        answer = cache_result["answer"]
        citations = cache_result.get("citations", [])
        tools_used = cache_result.get("tools", [])

        _audit(session_id, "assistant", {
            "text": answer, "tools": tools_used, "cacheHit": True,
        })

        # Still append this to session memory so continuity works.
        try:
            mem.session_append(
                session_id=session_id,
                user_id=user_id,
                new_user_msg={"text": user_prompt},
                new_assistant_msg={"text": answer, "cacheHit": True},
                tool_trace=[],
            )
        except Exception as e:
            logger.warning("session append (cache-hit) failed: %s", e)

        return {
            "sessionId": session_id,
            "answer": answer,
            "citations": citations,
            "tools": tools_used,
            "modelId": MODEL_ID,
            "memoryUsage": {
                "cache": {
                    "hit": True,
                    "topScore": cache_result.get("topScore"),
                    "cacheId": cache_result.get("cacheId"),
                    "checkedInMs": cache_ms,
                },
                "session": None,
                "workingMemory": {"toolCalls": 0, "hopsUsed": 0},
                "episodic": [],
                "procedural": [],
                "shortTermShared": [],
                "longTermShared": [],
                "extraction": {"skippedReason": "cache-hit"},
                "timings": {
                    "embedMs": embed_ms,
                    "cacheMs": cache_ms,
                    "totalMs": total_ms,
                },
            },
        }

    # ── 3. RECALL from long-term + shared + session memory ─────────────────
    bundle = mem.assemble_memory_bundle(
        prompt=user_prompt,
        prompt_embedding=prompt_embedding,
        session_id=session_id,
        user_id=user_id,
    )
    session_raw = bundle.pop("_sessionRaw", {"messages": [], "summary": ""})

    # ── 4. Assemble system prompt with memory context ──────────────────────
    memory_block = mem.format_memory_for_prompt(bundle)
    system_text = SYSTEM_PROMPT_BASE
    if memory_block:
        system_text = SYSTEM_PROMPT_BASE + "\n" + memory_block

    # ── 5. Build messages: prior session turns + current prompt ────────────
    messages: List[Dict[str, Any]] = mem.session_build_prior_context(session_raw)
    messages.append({"role": "user", "content": [{"text": user_prompt}]})

    # ── 6. Bedrock Converse loop (working memory = tool trace) ─────────────
    citations: List[Dict[str, Any]] = []
    tool_trace: List[Dict[str, Any]] = []
    hops_used = 0
    answer_text = ""

    for hop in range(MAX_TOOL_LOOPS):
        hops_used = hop + 1
        resp = _converse(messages, system_text, tools=TOOL_SPECS)
        out_msg = (resp.get("output") or {}).get("message")
        if not out_msg:
            raise BedrockProxyError(
                f"missing output.message in Bedrock response: {json.dumps(resp)[:400]}"
            )
        stop_reason = resp.get("stopReason")
        messages.append(out_msg)

        if stop_reason != "tool_use":
            text_parts = [b.get("text", "") for b in out_msg.get("content", []) if "text" in b]
            answer_text = "\n".join(t for t in text_parts if t).strip()
            break

        tool_results = []
        for block in out_msg.get("content", []):
            if "toolUse" not in block:
                continue
            tu = block["toolUse"]
            name = tu["name"]
            args = tu.get("input", {})
            backend = TOOLS_BACKEND.get(name)
            if backend is None:
                result = {"error": f"unknown tool: {name}"}
            else:
                try:
                    result = backend(args)
                except Exception as e:
                    result = {"error": str(e)}

            if name == "vector_search" and isinstance(result, dict):
                for it in result.get("items", []):
                    cid = it.get("_id")
                    if cid:
                        citations.append({
                            "id": cid,
                            "kind": result.get("corpus", "knowledge"),
                            "title": it.get("title") or it.get("summary"),
                            "section": it.get("section"),
                        })
            elif name == "search_engineering_manual" and isinstance(result, dict):
                for p in result.get("pages", []):
                    citations.append({
                        "id": p.get("_id"),
                        "kind": "manual",
                        "title": p.get("manualTitle") or p.get("_id"),
                        "section": f"ch{p.get('section')} — {p.get('sectionTitle', '')}",
                    })
            elif name == "diagnose_issue" and isinstance(result, dict):
                for inc in (result.get("similarPastIncidents") or []):
                    if inc.get("_id"):
                        citations.append({
                            "id": inc["_id"],
                            "kind": "incident",
                            "title": inc.get("summary") or inc.get("_id"),
                            "section": inc.get("severity"),
                        })
                for wo in (result.get("activeWorkOrders") or []):
                    if wo.get("_id"):
                        citations.append({
                            "id": wo["_id"],
                            "kind": "work_order",
                            "title": wo.get("action") or wo["_id"],
                            "section": wo.get("status"),
                        })
            elif name == "open_work_order" and isinstance(result, dict) and result.get("created"):
                wo = result.get("workOrder") or {}
                citations.append({
                    "id": wo.get("_id"),
                    "kind": "ai_work_order",
                    "title": f"AI created · {wo.get('action', '')}",
                    "section": f"{wo.get('severity', '?')} · {wo.get('status', '?')}",
                })

            tool_trace.append({"name": name, "input": args, "result": _normalize_for_audit(result)})
            tool_results.append({
                "toolResult": {
                    "toolUseId": tu["toolUseId"],
                    "content": [{"json": _normalize_for_audit(result)}],
                }
            })

        messages.append({"role": "user", "content": tool_results})
    else:
        answer_text = "(stopped after maximum tool-use hops)"

    _audit(session_id, "assistant", {"text": answer_text, "tools": tool_trace})

    # ── 7. Save to session memory ──────────────────────────────────────────
    try:
        mem.session_append(
            session_id=session_id,
            user_id=user_id,
            new_user_msg={"text": user_prompt},
            new_assistant_msg={"text": answer_text},
            tool_trace=tool_trace,
        )
    except Exception as e:
        logger.warning("session append failed: %s", e)

    # ── 8. Cache the (prompt -> answer) if worth caching ───────────────────
    cache_id = ""
    if answer_text and not answer_text.startswith("(stopped"):
        cache_id = mem.cache_store(
            prompt=user_prompt,
            prompt_embedding=prompt_embedding,
            answer=answer_text,
            citations=citations,
            tools=tool_trace,
        )

    # ── 9. Kick off async extractor for long-term memory ───────────────────
    _run_extractor_async(session_id, user_id, user_prompt, answer_text, tool_trace)

    total_ms = int((time.perf_counter() - t_turn_start) * 1000)

    return {
        "sessionId": session_id,
        "answer": answer_text,
        "citations": citations,
        "tools": tool_trace,
        "modelId": MODEL_ID,
        "memoryUsage": {
            "cache": {
                "hit": False,
                "topScore": (cache_result or {}).get("topScore"),
                "checkedInMs": cache_ms,
                "stored": bool(cache_id),
                "storedAs": cache_id or None,
            },
            "session": bundle.get("session"),
            "workingMemory": {
                "toolCalls": len(tool_trace),
                "hopsUsed": hops_used,
                "trace": [{"name": t["name"], "input": t.get("input")} for t in tool_trace],
            },
            "episodic": bundle.get("episodic", []),
            "procedural": bundle.get("procedural", []),
            "shortTermShared": bundle.get("shortTermShared", []),
            "longTermShared": bundle.get("longTermShared", []),
            "extraction": {"scheduled": True, "runsAsync": True},
            "timings": {
                "embedMs": embed_ms,
                "cacheMs": cache_ms,
                **(bundle.get("timings") or {}),
                "totalMs": total_ms,
            },
        },
    }
