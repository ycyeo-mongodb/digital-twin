"""Live MongoDB driver command monitor for the Leafy Digital Twin.

Uses pymongo's CommandListener hook to record EVERY command the driver sends
to Atlas, so the UI can render a real-time "MongoDB Live Query Dissector"
similar to Compass' live profile.

The listener is registered globally at import time. From that point on, any
`MongoClient` created in this process feeds this buffer.
"""

from __future__ import annotations

import collections
import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

from bson import ObjectId
from pymongo import monitoring


def _to_json_safe(v: Any, depth: int = 0) -> Any:
    """Recursively coerce bson / datetime / bytes into JSON-friendly types.

    Keeps the shape (dicts stay dicts, lists stay lists) so the "command preview"
    still looks like a MongoDB command. Only leaf types are converted.
    """
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, ObjectId):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, bytes):
        return f"<bytes:{len(v)}B>"
    if depth > 6:
        return f"<truncated:{type(v).__name__}>"
    if isinstance(v, dict):
        return {str(k): _to_json_safe(val, depth + 1) for k, val in v.items()}
    if isinstance(v, (list, tuple)):
        return [_to_json_safe(x, depth + 1) for x in v[:80]]
    # Fallback for numpy floats, Decimal128, etc.
    try:
        return str(v)
    except Exception:
        return f"<{type(v).__name__}>"


# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

MAX_OPS = 400              # ring buffer size
RATE_WINDOW_S = 5.0        # window for ops/sec computation
IGNORE_COMMANDS = {
    "ping", "hello", "isMaster", "buildInfo",
    "endSessions", "killCursors", "abortTransaction",
    "commitTransaction", "getMore",
    "listCollections", "listIndexes", "listSearchIndexes",
}


# ---------------------------------------------------------------------------
# State (module-level so the listener + REST handlers share it)
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_ops: Deque[Dict[str, Any]] = collections.deque(maxlen=MAX_OPS)
# rate_events entries: (timestamp, op_count, doc_count)
_rate_events: Deque[Tuple[float, int, int]] = collections.deque(maxlen=4000)
_totals = {
    "opsTotal": 0,
    "opsFailed": 0,
    "docsWritten": 0,
    "byOp": collections.Counter(),
    "byCollection": collections.Counter(),
    "startedAt": datetime.now(timezone.utc),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _brief_json(obj: Any, max_chars: int = 300) -> str:
    try:
        s = json.dumps(obj, default=str, ensure_ascii=False)
    except Exception:
        s = str(obj)
    return s if len(s) <= max_chars else s[: max_chars - 1] + "…"


def _collection_of(cmd_name: str, command: Dict[str, Any]) -> str:
    v = command.get(cmd_name)
    return v if isinstance(v, str) else "—"


def _format_code(db_name: str, cmd_name: str, command: Dict[str, Any]) -> str:
    """Render the driver command as MongoDB shell syntax for readability."""
    coll = _collection_of(cmd_name, command)
    ns = f"{db_name}.{coll}" if coll != "—" else db_name

    if cmd_name == "insert":
        n = len(command.get("documents") or [])
        return f"db.{coll}.insertMany([{n} document{'s' if n != 1 else ''}])"

    if cmd_name == "update":
        u = ((command.get("updates") or []) + [{}])[0]
        upsert = ", { upsert: true }" if u.get("upsert") else ""
        multi = ".updateMany" if u.get("multi") else ".updateOne"
        return f"db.{coll}{multi}({_brief_json(u.get('q', {}))}, {_brief_json(u.get('u', {}))}{upsert})"

    if cmd_name == "delete":
        d = ((command.get("deletes") or []) + [{}])[0]
        many = ".deleteMany" if (d.get("limit") == 0) else ".deleteOne"
        return f"db.{coll}{many}({_brief_json(d.get('q', {}))})"

    if cmd_name == "find":
        f = _brief_json(command.get("filter", {}))
        proj = command.get("projection")
        limit = command.get("limit")
        sort = command.get("sort")
        tail = ""
        if proj:
            tail += f", {_brief_json(proj)}"
        expr = f"db.{coll}.find({f}{tail})"
        if sort:
            expr += f".sort({_brief_json(sort)})"
        if limit:
            expr += f".limit({limit})"
        return expr

    if cmd_name == "aggregate":
        pipeline = command.get("pipeline") or []
        # Detect $vectorSearch — the star operator for the demo
        for stage in pipeline:
            if isinstance(stage, dict) and "$vectorSearch" in stage:
                vs = stage["$vectorSearch"]
                idx = vs.get("index")
                path = vs.get("path")
                k = vs.get("limit")
                cand = vs.get("numCandidates")
                filt = vs.get("filter")
                filt_txt = f", filter: {_brief_json(filt)}" if filt else ""
                return (
                    f"db.{coll}.aggregate([{{$vectorSearch: {{"
                    f"index: '{idx}', path: '{path}', limit: {k}, numCandidates: {cand}{filt_txt}"
                    f"}}}}, …])"
                )
            if isinstance(stage, dict) and "$search" in stage:
                return f"db.{coll}.aggregate([{{$search: {_brief_json(stage['$search'])}}}, …])"
        stages = ", ".join(list(stage.keys())[0] for stage in pipeline if isinstance(stage, dict) and stage)
        return f"db.{coll}.aggregate([{stages or f'{len(pipeline)} stages'}])"

    if cmd_name == "findAndModify":
        return (
            f"db.{coll}.findOneAndUpdate("
            f"{_brief_json(command.get('query', {}))}, "
            f"{_brief_json(command.get('update', {}))})"
        )

    if cmd_name == "count":
        return f"db.{coll}.countDocuments({_brief_json(command.get('query', {}))})"

    if cmd_name == "distinct":
        return f"db.{coll}.distinct('{command.get('key')}', {_brief_json(command.get('query', {}))})"

    if cmd_name == "createIndexes":
        idxs = command.get("indexes") or []
        return f"db.{coll}.createIndex({_brief_json(idxs[0].get('key', {})) if idxs else '?'})"

    if cmd_name == "createSearchIndexes":
        idxs = command.get("indexes") or []
        names = ", ".join(i.get("name", "?") for i in idxs)
        return f"db.{coll}.createSearchIndex({{ {names} }})"

    if cmd_name == "listSearchIndexes":
        return f"db.{coll}.getSearchIndexes()"

    if cmd_name == "aggregate":
        return f"db.{coll}.aggregate([…])"

    if cmd_name == "getMore":
        cid = command.get("collection", coll)
        return f"cursor(getMore, {cid})"

    return f"db.{coll}.{cmd_name}(…)"


def _label_for_collection(coll: str) -> str:
    """Human-friendly label for what a collection represents in the demo."""
    labels = {
        "twins": "digital twin state",
        "telemetry_ts": "time-series telemetry",
        "events": "predictive events + past incidents",
        "work_orders": "CMMS work orders",
        "knowledge": "RAG · semantic memory",
        "production": "production batches",
        "chat_audit": "chat audit log",
        "chat_sessions": "session memory",
        "semantic_cache": "semantic cache",
        "memories": "episodic memory",
        "procedures": "procedural memory (playbooks)",
        "shift_context": "shared short-term (shift blackboard)",
        "team_memory": "shared long-term (institutional knowledge)",
        "engineering_manuals": "OEM engineering manuals (chunked + embedded)",
    }
    return labels.get(coll, coll)


def _purpose_for(cmd_name: str, coll: str) -> str:
    """Best-effort description of what this specific op is doing."""
    label = _label_for_collection(coll)
    if cmd_name == "insert" and coll == "telemetry_ts":
        return "Simulator batch-writes telemetry ticks (time-series collection)."
    if cmd_name == "update" and coll == "twins":
        return "Risk scorer updates the twin document with fresh state + risk."
    if cmd_name == "insert" and coll == "events":
        return "Alert engine raises an event when risk crosses a threshold."
    if cmd_name == "insert" and coll == "chat_audit":
        return "Chat orchestrator appends a turn to the audit log."
    if cmd_name == "aggregate" and coll == "knowledge":
        return "RAG vector search over manuals / SOPs / notes ($vectorSearch)."
    if cmd_name == "aggregate" and coll == "events":
        return "Vector search over past incidents ($vectorSearch)."
    if cmd_name == "aggregate" and coll == "procedures":
        return "Recall procedural memory (playbooks) via $vectorSearch."
    if cmd_name == "aggregate" and coll == "memories":
        return "Recall episodic memory via $vectorSearch."
    if cmd_name == "aggregate" and coll == "team_memory":
        return "Recall institutional knowledge via $vectorSearch."
    if cmd_name == "aggregate" and coll == "semantic_cache":
        return "Semantic cache lookup for the current prompt."
    if cmd_name == "aggregate" and coll == "telemetry_ts":
        return "Time-bucketed telemetry aggregation for a chart or agent tool."
    if cmd_name == "find" and coll == "chat_sessions":
        return "Load session memory (prior turns) for the current session."
    if cmd_name == "update" and coll == "chat_sessions":
        return "Persist the current turn into session memory."
    if cmd_name == "insert" and coll == "memories":
        return "Extractor commits a durable episodic fact to long-term memory."
    if cmd_name == "insert" and coll == "procedures":
        return "Extractor commits a durable procedural playbook."
    if cmd_name == "insert" and coll == "semantic_cache":
        return "Cache the (prompt, answer) pair for reuse (TTL 24h)."
    if cmd_name == "find" and coll == "twins":
        return "Read twin(s) — dashboard / risk inbox / agent tool."
    return f"{cmd_name} on {label}."


# ---------------------------------------------------------------------------
# The listener itself
# ---------------------------------------------------------------------------

class DigitalTwinCommandListener(monitoring.CommandListener):
    """Records every non-noisy driver command for the UI to inspect."""

    def __init__(self) -> None:
        # request_id -> (start_perf, command_name, command_dict, database_name)
        self._pending: Dict[int, Tuple[float, str, Dict[str, Any], str]] = {}
        self._plock = threading.Lock()

    def started(self, event: monitoring.CommandStartedEvent) -> None:  # noqa: D401
        if event.command_name in IGNORE_COMMANDS:
            return
        with self._plock:
            self._pending[event.request_id] = (
                time.perf_counter(),
                event.command_name,
                dict(event.command),
                event.database_name,
            )

    def _finish(self, event, ok: bool, err: Optional[str]) -> None:
        with self._plock:
            pending = self._pending.pop(event.request_id, None)
        if not pending:
            return
        start, cmd_name, cmd_body, db_name = pending
        coll = _collection_of(cmd_name, cmd_body)
        reply = getattr(event, "reply", None) or {}
        n_returned: Optional[int] = None
        if isinstance(reply.get("cursor"), dict) and isinstance(reply["cursor"].get("firstBatch"), list):
            n_returned = len(reply["cursor"]["firstBatch"])
        elif isinstance(reply.get("n"), int):
            n_returned = reply["n"]
        elif isinstance(reply.get("nInserted"), int):
            n_returned = reply["nInserted"]

        duration_ms = round((time.perf_counter() - start) * 1000, 2)

        record = {
            "id": f"{event.request_id}-{int(start * 1000)}",
            "ts": datetime.now(timezone.utc).isoformat(),
            "op": cmd_name,
            "collection": coll,
            "collectionLabel": _label_for_collection(coll),
            "database": db_name,
            "code": _format_code(db_name, cmd_name, cmd_body),
            "purpose": _purpose_for(cmd_name, coll),
            "durationMs": duration_ms,
            "nReturned": n_returned,
            "docsInBatch": len(cmd_body.get("documents") or []) if cmd_name == "insert" else None,
            "ok": ok,
            "error": err,
        }
        # Include a short preview of the command body for the drilldown view.
        preview: Dict[str, Any] = {}
        for k in ("filter", "sort", "projection", "limit", "pipeline",
                  "query", "update", "updates", "deletes"):
            if k in cmd_body:
                preview[k] = _to_json_safe(cmd_body[k])
        # `documents` is often huge (bulk telemetry); show only the first two.
        if "documents" in cmd_body:
            docs = cmd_body.get("documents") or []
            preview["documents"] = _to_json_safe(docs[:2])
            if len(docs) > 2:
                preview["_docsTotal"] = len(docs)
        record["commandPreview"] = preview

        docs_in_batch = record.get("docsInBatch") or 0
        # Also count docs written by update/delete's n field
        docs_from_reply = 0
        if cmd_name in ("update", "delete") and isinstance(reply.get("n"), int):
            docs_from_reply = reply["n"]

        with _lock:
            _ops.append(record)
            _totals["opsTotal"] += 1
            if not ok:
                _totals["opsFailed"] += 1
            _totals["byOp"][cmd_name] += 1
            _totals["byCollection"][coll] += 1
            _totals["docsWritten"] += docs_in_batch + docs_from_reply
            _rate_events.append((
                time.perf_counter(),
                1,
                docs_in_batch + docs_from_reply,
            ))

    def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
        self._finish(event, ok=True, err=None)

    def failed(self, event: monitoring.CommandFailedEvent) -> None:
        err = None
        try:
            err = str(event.failure)[:400]
        except Exception:
            err = "unknown error"
        self._finish(event, ok=False, err=err)


# ---------------------------------------------------------------------------
# Public API for the REST handlers
# ---------------------------------------------------------------------------

def get_ops(limit: int = 40, exclude_op: Optional[List[str]] = None,
            only_collection: Optional[str] = None) -> List[Dict[str, Any]]:
    with _lock:
        buf = list(_ops)
    if exclude_op:
        excl = set(exclude_op)
        buf = [o for o in buf if o["op"] not in excl]
    if only_collection:
        buf = [o for o in buf if o["collection"] == only_collection]
    return list(reversed(buf))[:limit]


def _rate_over_window(window_s: float = RATE_WINDOW_S) -> Tuple[float, float]:
    """Return (opsPerSec, docsPerSec) over the last `window_s` seconds."""
    now = time.perf_counter()
    with _lock:
        events = [(t, o, d) for t, o, d in _rate_events if now - t <= window_s]
    if len(events) < 2:
        return 0.0, 0.0
    span = max(0.1, events[-1][0] - events[0][0])
    ops = sum(o for _, o, _ in events)
    docs = sum(d for _, _, d in events)
    return round(ops / span, 1), round(docs / span, 1)


def get_stats() -> Dict[str, Any]:
    with _lock:
        top_op = _totals["byOp"].most_common(5)
        top_coll = _totals["byCollection"].most_common(8)
        totals = {
            "opsTotal": _totals["opsTotal"],
            "opsFailed": _totals["opsFailed"],
            "docsWritten": _totals["docsWritten"],
            "startedAt": _totals["startedAt"].isoformat(),
        }
        buf_len = len(_ops)
    ops_ps, docs_ps = _rate_over_window()
    return {
        **totals,
        "opsPerSec": ops_ps,
        "docsPerSec": docs_ps,
        "bufferedOps": buf_len,
        "byOp": [{"op": k, "count": v} for k, v in top_op],
        "byCollection": [{"collection": k, "label": _label_for_collection(k), "count": v} for k, v in top_coll],
    }


def clear_buffer() -> None:
    """Reset the ring buffer (used by /api/monitor/clear)."""
    with _lock:
        _ops.clear()
        _rate_events.clear()
        _totals["opsTotal"] = 0
        _totals["opsFailed"] = 0
        _totals["docsWritten"] = 0
        _totals["byOp"].clear()
        _totals["byCollection"].clear()
        _totals["startedAt"] = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Global registration — must happen BEFORE the first MongoClient is created
# ---------------------------------------------------------------------------

_LISTENER: Optional[DigitalTwinCommandListener] = None


def install_listener() -> None:
    """Register the global listener. Idempotent; safe to call multiple times."""
    global _LISTENER
    if _LISTENER is not None:
        return
    _LISTENER = DigitalTwinCommandListener()
    monitoring.register(_LISTENER)


# Install on import so any client instantiated later is captured.
install_listener()
