"""Leafy Digital Twin — FastAPI server.

Endpoints:
  GET  /                         -> 3D shop floor UI
  GET  /api/twins                -> all twins (current state + risk)
  GET  /api/twins/{id}           -> one twin (with recent telemetry + events)
  GET  /api/twins/{id}/telemetry -> recent time series
  GET  /api/events?limit=20      -> recent events
  POST /api/chat                 -> chatbot turn
  POST /api/work-orders          -> create a work order (user-confirmed)
  GET  /api/work-orders          -> list work orders
  GET  /api/stream               -> Server-Sent Events stream of twin/event changes
                                     (driven by MongoDB Change Streams)
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from db import (
    ensure_indexes,
    ensure_search_indexes,
    events,
    get_client,
    telemetry_ts,
    twins,
    work_orders,
)
from sim import SIM, reset_twins_to_baseline
import memory as mem
import driver_monitor


# ---------------------------------------------------------------------------
# Lifespan: index setup + change-stream broadcaster
# ---------------------------------------------------------------------------

_subscribers: List[asyncio.Queue] = []
_change_threads: List[Any] = []
APP_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        get_client().admin.command("ping")
        print("MongoDB Atlas: connected")
    except Exception as e:
        print(f"MongoDB Atlas: connection failed -> {e}")
    try:
        ensure_indexes()
    except Exception as e:
        print(f"ensure_indexes warning: {e}")
    try:
        status = ensure_search_indexes()
        if status["created"]:
            print(f"vector indexes requested: {', '.join(status['created'])}")
        if status["errors"]:
            print(f"vector index errors: {status['errors']}")
    except Exception as e:
        print(f"ensure_search_indexes warning: {e}")

    # Fresh page load = healthy plant. Reset every twin to baseline so the
    # user sees all-green until they press "Start simulation".
    try:
        summary = reset_twins_to_baseline()
        print(f"twins reset to baseline on startup: {summary}")
    except Exception as e:
        print(f"twin baseline reset warning: {e}")

    _start_change_stream_threads()
    yield


app = FastAPI(title="Leafy Digital Twin", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")


def _strip(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in ("vector", "embedding")}


def _serialize(obj: Any) -> Any:
    """Recursively convert ObjectId / datetime to JSON-friendly types."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, list):
        return [_serialize(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------------------
# Static index
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(APP_DIR / "templates" / "index.html")


@app.get("/app")
def app_index():
    return FileResponse(APP_DIR / "templates" / "index.html")


@app.get("/index.html")
def index_html():
    return FileResponse(APP_DIR / "templates" / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---------------------------------------------------------------------------
# Twins
# ---------------------------------------------------------------------------

@app.get("/api/twins")
def list_twins(
    line: Optional[str] = None,
    type: Optional[str] = None,
    risk_gte: Optional[float] = Query(None, alias="riskGte"),
):
    q: Dict[str, Any] = {}
    if line:
        q["line"] = line
    if type:
        q["type"] = type
    if risk_gte is not None:
        q["predictedRisk.score"] = {"$gte": float(risk_gte)}
    docs = list(twins().find(q).sort("predictedRisk.score", -1))
    return {"count": len(docs), "items": _serialize([_strip(d) for d in docs])}


@app.get("/api/twins/{twin_id}")
def get_twin(twin_id: str):
    doc = twins().find_one({"_id": twin_id})
    if not doc:
        raise HTTPException(404, f"twin {twin_id} not found")
    # Last 60 telemetry samples for sparklines.
    recent = list(
        telemetry_ts()
        .find({"asset.id": twin_id})
        .sort("ts", -1)
        .limit(60)
    )
    recent_events = list(
        events()
        .find({"assetId": twin_id})
        .sort("ts", -1)
        .limit(8)
    )
    return _serialize(
        {
            "twin": _strip(doc),
            "telemetry": list(reversed(recent)),
            "events": [_strip(e) for e in recent_events],
        }
    )


@app.get("/api/twins/{twin_id}/telemetry")
def telemetry(
    twin_id: str,
    minutes: int = Query(60, ge=1, le=24 * 60),
    metric: Optional[str] = None,
):
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=minutes)
    cursor = (
        telemetry_ts()
        .find({"asset.id": twin_id, "ts": {"$gte": start, "$lte": end}})
        .sort("ts", 1)
    )
    samples = list(cursor)
    if metric:
        samples = [
            {"ts": s["ts"], "value": s["metrics"].get(metric)}
            for s in samples
            if metric in s.get("metrics", {})
        ]
    return _serialize({"assetId": twin_id, "count": len(samples), "samples": samples})


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@app.get("/api/events")
def list_events(limit: int = Query(20, ge=1, le=200), status: Optional[str] = None):
    q: Dict[str, Any] = {}
    if status:
        q["status"] = status
    docs = list(events().find(q).sort("ts", -1).limit(limit))
    return _serialize({"count": len(docs), "items": [_strip(d) for d in docs]})


# ---------------------------------------------------------------------------
# Work orders
# ---------------------------------------------------------------------------

class WorkOrderIn(BaseModel):
    assetId: str
    action: str
    partNumber: Optional[str] = None
    estDowntimeMin: int = 0
    scheduledFor: Optional[str] = None
    notes: Optional[str] = ""
    confirmed: bool = Field(False, description="must be True for the WO to be inserted")


@app.post("/api/work-orders")
def create_work_order(wo: WorkOrderIn):
    if not wo.confirmed:
        raise HTTPException(400, "confirmed=true is required")
    import uuid

    wo_id = f"WO-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    doc = {
        "_id": wo_id,
        "assetId": wo.assetId,
        "type": "preventive",
        "action": wo.action,
        "parts": [{"sku": wo.partNumber, "qty": 1}] if wo.partNumber else [],
        "estDowntimeMin": wo.estDowntimeMin,
        "scheduledFor": wo.scheduledFor,
        "notes": wo.notes,
        "status": "scheduled",
        "createdAt": datetime.now(timezone.utc),
        "createdBy": "user:ui",
        "approvalStatus": "approved",
    }
    work_orders().insert_one(doc)
    twins().update_one(
        {"_id": wo.assetId},
        {"$addToSet": {"maintenance.openWorkOrders": wo_id}},
    )
    return _serialize({"ok": True, "workOrder": doc})


@app.get("/api/work-orders")
def list_work_orders(asset_id: Optional[str] = Query(None, alias="assetId")):
    q: Dict[str, Any] = {}
    if asset_id:
        q["assetId"] = asset_id
    docs = list(work_orders().find(q).sort("createdAt", -1).limit(50))
    return _serialize({"count": len(docs), "items": docs})


class WorkOrderAckIn(BaseModel):
    technician: str = "tech.on-shift"
    note: Optional[str] = None


@app.post("/api/work-orders/{wo_id}/acknowledge")
def acknowledge_work_order(wo_id: str, req: WorkOrderAckIn):
    """Technician acknowledgement: moves a pending_technician_ack WO into 'in_progress'.

    This is the human-in-the-loop confirmation for AI-created critical work orders.
    """
    wo = work_orders().find_one({"_id": wo_id})
    if not wo:
        raise HTTPException(404, f"work order {wo_id} not found")
    if wo.get("status") not in ("pending_technician_ack", "scheduled", "open"):
        raise HTTPException(400, f"work order {wo_id} status '{wo.get('status')}' cannot be acknowledged")

    now = datetime.now(timezone.utc)
    updates = {
        "status": "in_progress",
        "acknowledgedAt": now,
        "acknowledgedBy": req.technician,
        "technician": req.technician,
    }
    if req.note:
        updates["ackNote"] = req.note
    work_orders().update_one({"_id": wo_id}, {"$set": updates})

    # Log the ack as an event so it shows in the SSE feed.
    try:
        events().insert_one({
            "_id": f"EVT-ACK-{now.strftime('%Y%m%dT%H%M%S%f')}-{wo_id}",
            "ts": now,
            "assetId": wo.get("assetId"),
            "severity": "info",
            "kind": "technician_ack",
            "summary": f"Technician {req.technician} acknowledged {wo_id} — work in progress.",
            "status": "open",
            "linkedWorkOrder": wo_id,
        })
    except Exception:
        pass

    return _serialize({"ok": True, "workOrder": {**wo, **updates}})


@app.post("/api/work-orders/{wo_id}/complete")
def complete_work_order(wo_id: str):
    """Mark a work order complete."""
    wo = work_orders().find_one({"_id": wo_id})
    if not wo:
        raise HTTPException(404, f"work order {wo_id} not found")
    now = datetime.now(timezone.utc)
    work_orders().update_one(
        {"_id": wo_id},
        {"$set": {"status": "completed", "completedAt": now}},
    )
    twins().update_one(
        {"_id": wo.get("assetId")},
        {"$pull": {"maintenance.openWorkOrders": wo_id}},
    )
    return _serialize({"ok": True, "workOrderId": wo_id})


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------

class ChatIn(BaseModel):
    prompt: str
    sessionId: Optional[str] = None
    userId: Optional[str] = None


@app.post("/api/chat")
def chat_endpoint(req: ChatIn):
    from chat import chat as run_chat

    try:
        result = run_chat(req.prompt, req.sessionId, req.userId)
    except Exception as e:
        raise HTTPException(500, f"chat error: {e}")
    return _serialize(result)


# ---------------------------------------------------------------------------
# Memory browser
# ---------------------------------------------------------------------------

@app.get("/api/memory")
def memory_browser(limit: int = Query(25, ge=1, le=100)):
    """Snapshot of every memory-layer collection for the UI panel."""
    return _serialize(mem.browser_snapshot(limit=limit))


@app.get("/api/memory/session/{session_id}")
def memory_session(session_id: str):
    """Full session state for one sessionId (used for the 'session memory' drilldown)."""
    doc = mem.session_load(session_id)
    return _serialize(doc)


# ---------------------------------------------------------------------------
# MongoDB Live Query Dissector — captures every driver command in real time
# ---------------------------------------------------------------------------

@app.get("/api/monitor/feed")
def monitor_feed(
    limit: int = Query(40, ge=1, le=200),
    exclude: Optional[str] = Query(None, description="Comma-separated ops to exclude, e.g. 'insert,update'"),
    collection: Optional[str] = Query(None, alias="col"),
):
    """Newest-first stream of MongoDB driver commands fired since app start."""
    excl = [x.strip() for x in exclude.split(",")] if exclude else None
    ops = driver_monitor.get_ops(limit=limit, exclude_op=excl, only_collection=collection)
    return _serialize({
        "ops": ops,
        "stats": driver_monitor.get_stats(),
    })


@app.get("/api/monitor/stats")
def monitor_stats():
    """Aggregate stats only (cheap for the UI's live rate strip)."""
    return _serialize(driver_monitor.get_stats())


@app.post("/api/monitor/clear")
def monitor_clear():
    """Reset the driver command ring buffer."""
    driver_monitor.clear_buffer()
    return {"ok": True}


# ---------------------------------------------------------------------------
# SSE — push twin + event changes from MongoDB Change Streams to all subscribers
# ---------------------------------------------------------------------------

def _start_change_stream_threads() -> None:
    """Start one background thread per watched collection. Each thread
    consumes a MongoDB Change Stream (blocking) and dispatches updates to
    every connected SSE subscriber via asyncio queues."""
    import threading

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()

    def runner(label: str, coll) -> None:
        while True:
            try:
                with coll.watch(full_document="updateLookup") as stream:
                    print(f"change stream attached: {label}")
                    for change in stream:
                        doc = change.get("fullDocument") or {}
                        payload = {
                            "kind": label,
                            "op": change.get("operationType"),
                            "id": change.get("documentKey", {}).get("_id"),
                            "doc": _serialize(_strip(doc)) if doc else None,
                        }
                        asyncio.run_coroutine_threadsafe(_broadcast(payload), loop)
            except Exception as e:
                # Standalone / non-replica-set deployments cannot use change streams.
                # Atlas is always a replica set so this should only happen with
                # connectivity hiccups; retry every 5 s.
                print(f"change stream {label} error ({e!r}); retrying in 5s")
                import time as _t

                _t.sleep(5)

    for label, coll in (("twins", twins()), ("events", events())):
        t = threading.Thread(target=runner, args=(label, coll), daemon=True, name=f"cs-{label}")
        t.start()
        _change_threads.append(t)


async def _broadcast(payload: Dict[str, Any]) -> None:
    dead = []
    for q in _subscribers:
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            dead.append(q)
    for q in dead:
        try:
            _subscribers.remove(q)
        except ValueError:
            pass


@app.get("/api/stream")
async def stream_changes():
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    _subscribers.append(q)

    async def gen() -> AsyncGenerator[Dict[str, Any], None]:
        try:
            # Send a hello so the client knows the stream is alive.
            yield {"event": "hello", "data": json.dumps({"ok": True})}
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield {"event": "change", "data": json.dumps(item)}
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            try:
                _subscribers.remove(q)
            except ValueError:
                pass

    return EventSourceResponse(gen())


# ---------------------------------------------------------------------------
# Simulator control — in-process, 1ms-capable, batched writes
# ---------------------------------------------------------------------------

class SimStartIn(BaseModel):
    intervalMs: float = Field(1.0, ge=0.1, le=5000.0)


@app.post("/api/sim/start")
def sim_start(req: SimStartIn = SimStartIn()):
    return _serialize(SIM.start(interval_ms=req.intervalMs))


@app.post("/api/sim/stop")
def sim_stop():
    return _serialize(SIM.stop())


@app.get("/api/sim/status")
def sim_status():
    return _serialize(SIM.status())


# ---------------------------------------------------------------------------
# Aggregate / dashboard helpers
# ---------------------------------------------------------------------------

@app.get("/api/dashboard")
def dashboard():
    docs = list(twins().find({}))
    by_risk = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    by_line: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        pr = d.get("predictedRisk") or {}
        lbl = pr.get("label", "low")
        by_risk[lbl] = by_risk.get(lbl, 0) + 1
        line = d.get("line", "OTHER")
        by_line.setdefault(line, {"count": 0, "maxRisk": 0.0})
        by_line[line]["count"] += 1
        by_line[line]["maxRisk"] = max(by_line[line]["maxRisk"], float(pr.get("score", 0.0)))

    n_open_events = events().count_documents({"status": "open"})
    n_open_wos = work_orders().count_documents({"status": {"$in": ["scheduled", "open", "in_progress"]}})

    # Rough cost calc (USD/h by line)
    cost_per_hour = {"BIW-L3": 150_000, "PAINT-L1": 150_000, "FA-L1": 90_000, "MACH-L2": 100_000, "LOGISTICS": 35_000}
    predicted_hours = 0.0
    predicted_cost = 0.0
    for d in docs:
        pr = d.get("predictedRisk") or {}
        s = float(pr.get("score", 0))
        if s >= 0.65:
            window = pr.get("predictedFailureWindow", {})
            hi = float(window.get("hoursMax", 24))
            est_hours = min(hi, 8.0) * (1.0 if s >= 0.85 else 0.5)
            predicted_hours += est_hours
            predicted_cost += est_hours * cost_per_hour.get(d.get("line"), 50_000)

    return _serialize(
        {
            "assets": len(docs),
            "byRisk": by_risk,
            "byLine": by_line,
            "openEvents": n_open_events,
            "openWorkOrders": n_open_wos,
            "predictedDowntimeHoursThisWeek": round(predicted_hours, 1),
            "predictedDowntimeCostUsd": int(predicted_cost),
        }
    )
