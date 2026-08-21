"""Memory layers for the Leafy Digital Twin agent.

Implements every memory tier described in the reference model, backed entirely
by MongoDB Atlas collections + Atlas Vector Search.

Layers
------
1. LLM-native      — parametric weights + current-turn context window (not persisted here)
2. Short-term
     2a. Working memory  — the current turn's tool-trace scratchpad (in-process)
     2b. Semantic cache  — recent (prompt, answer) pairs keyed by embedding similarity
     2c. Session memory  — rolling window of prior turns + running summary
     2d. Shared short-term — per-shift blackboard visible to every agent this shift
3. Long-term
     3a. Episodic memory   — distilled facts extracted from past turns
     3b. Semantic memory   — domain RAG (knowledge collection, already existed)
     3c. Procedural memory — playbooks / SOP-shaped rules learned or seeded
     3d. Shared long-term  — cross-shift/cross-plant institutional knowledge
     3e. Entity memory     — per-asset state (twins collection, already existed)
4. Retrieval layer — $vectorSearch aggregation itself; not a collection

All I/O funnels through this module so the chat orchestrator stays small.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from db import (
    chat_sessions,
    memories,
    procedures,
    semantic_cache,
    shift_context,
    team_memory,
)
from embeddings import embed_one

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

CACHE_SIMILARITY_THRESHOLD = float(os.environ.get("MEMORY_CACHE_THRESHOLD", "0.95"))
CACHE_TTL_HOURS = int(os.environ.get("MEMORY_CACHE_TTL_HOURS", "24"))
SESSION_KEEP_MESSAGES = int(os.environ.get("MEMORY_SESSION_KEEP", "12"))
SESSION_SUMMARIZE_AT = int(os.environ.get("MEMORY_SESSION_SUMMARIZE_AT", "16"))
EPISODIC_TOP_K = int(os.environ.get("MEMORY_EPISODIC_K", "3"))
PROCEDURAL_TOP_K = int(os.environ.get("MEMORY_PROCEDURAL_K", "2"))
TEAM_TOP_K = int(os.environ.get("MEMORY_TEAM_K", "2"))
SHIFT_LIMIT = int(os.environ.get("MEMORY_SHIFT_LIMIT", "3"))

# Prompts that should never be served from cache (they ask for "now"-shaped answers
# or represent write actions).
_FRESH_INTENT_TOKENS = (
    "right now", "just now", "at the moment", "current status",
    "latest", "current", " now?", "today", "this shift",
    "create", "open work order", "schedule", "book", "trigger",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _current_shift_id() -> str:
    """Simple two-shift model: day (06:00-18:00) / night (18:00-06:00) UTC.
    Real deployments pass this from the auth context — here we derive it."""
    now = _now()
    label = "day" if 6 <= now.hour < 18 else "night"
    ref = now if now.hour >= 6 else (now - timedelta(days=1))
    return f"{label}-{ref.strftime('%Y-%m-%d')}"


def _strip_vectors(doc: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(doc, dict):
        return doc
    return {
        k: v for k, v in doc.items()
        if k not in ("vector", "embedding", "summaryEmbedding", "promptEmbedding")
    }


# ---------------------------------------------------------------------------
# 2b. Semantic cache
# ---------------------------------------------------------------------------

def cache_should_bypass(prompt: str) -> bool:
    p = prompt.lower()
    return any(tok in p for tok in _FRESH_INTENT_TOKENS)


def cache_lookup(prompt: str, prompt_embedding: List[float]) -> Optional[Dict[str, Any]]:
    """Return the top cached answer above the similarity threshold, else None."""
    if cache_should_bypass(prompt):
        return {"bypass": True}

    pipeline = [
        {
            "$vectorSearch": {
                "index": "cache_vec",
                "path": "embedding",
                "queryVector": prompt_embedding,
                "numCandidates": 50,
                "limit": 1,
            }
        },
        {
            "$project": {
                "embedding": 0,
                "score": {"$meta": "vectorSearchScore"},
            }
        },
    ]
    try:
        hits = list(semantic_cache().aggregate(pipeline))
    except Exception as e:
        logger.warning("cache lookup failed: %s", e)
        return None

    if not hits:
        return None
    top = hits[0]
    score = float(top.get("score", 0.0))
    if score < CACHE_SIMILARITY_THRESHOLD:
        return {"miss": True, "topScore": score}

    # Bump hit counter
    try:
        semantic_cache().update_one(
            {"_id": top["_id"]},
            {"$inc": {"hits": 1}, "$set": {"lastHitAt": _now()}},
        )
    except Exception:
        pass

    return {
        "hit": True,
        "topScore": score,
        "cacheId": top["_id"],
        "promptText": top.get("promptText"),
        "answer": top.get("answer"),
        "citations": top.get("citations", []),
        "tools": top.get("tools", []),
    }


def cache_store(prompt: str, prompt_embedding: List[float], answer: str,
                citations: List[Dict], tools: List[Dict]) -> str:
    if not answer or cache_should_bypass(prompt):
        return ""
    doc_id = f"cache-{uuid.uuid4().hex[:12]}"
    doc = {
        "_id": doc_id,
        "promptText": prompt,
        "embedding": prompt_embedding,
        "answer": answer,
        "citations": citations,
        "tools": [{"name": t.get("name")} for t in tools],  # trim heavy tool payloads
        "hits": 0,
        "createdAt": _now(),
        "expiresAt": _now() + timedelta(hours=CACHE_TTL_HOURS),
    }
    try:
        semantic_cache().insert_one(doc)
    except Exception as e:
        logger.warning("cache store failed: %s", e)
    return doc_id


# ---------------------------------------------------------------------------
# 2c. Session / checkpoint memory
# ---------------------------------------------------------------------------

def session_load(session_id: str) -> Dict[str, Any]:
    """Return the persisted session doc, or a fresh empty one."""
    if not session_id:
        return {"messages": [], "summary": "", "turnCount": 0}
    doc = chat_sessions().find_one({"_id": session_id}) or {}
    return {
        "sessionId": session_id,
        "userId": doc.get("userId"),
        "messages": doc.get("messages", []),
        "summary": doc.get("summary", ""),
        "turnCount": doc.get("turnCount", 0),
        "createdAt": doc.get("createdAt"),
        "updatedAt": doc.get("updatedAt"),
    }


def session_append(session_id: str, user_id: Optional[str],
                   new_user_msg: Dict[str, Any],
                   new_assistant_msg: Dict[str, Any],
                   tool_trace: List[Dict[str, Any]]) -> None:
    """Append the current turn to the session doc. Keep only the last N verbatim messages."""
    now = _now()
    turn = {
        "ts": now,
        "userMessage": new_user_msg,
        "assistantMessage": new_assistant_msg,
        "toolTrace": tool_trace,
    }
    chat_sessions().update_one(
        {"_id": session_id},
        {
            "$setOnInsert": {"createdAt": now, "userId": user_id},
            "$set": {"updatedAt": now},
            "$inc": {"turnCount": 1},
            "$push": {"messages": {"$each": [turn], "$slice": -SESSION_KEEP_MESSAGES}},
        },
        upsert=True,
    )


def session_build_prior_context(session: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return prior messages in Bedrock Converse shape for the model to see."""
    out: List[Dict[str, Any]] = []
    if session.get("summary"):
        out.append({
            "role": "user",
            "content": [{"text": f"[session summary so far]\n{session['summary']}"}],
        })
    for turn in session.get("messages", []):
        um = turn.get("userMessage") or {}
        am = turn.get("assistantMessage") or {}
        if um.get("text"):
            out.append({"role": "user", "content": [{"text": um["text"]}]})
        if am.get("text"):
            out.append({"role": "assistant", "content": [{"text": am["text"]}]})
    return out


def session_update_summary(session_id: str, summary: str, summary_embedding: List[float]) -> None:
    chat_sessions().update_one(
        {"_id": session_id},
        {"$set": {"summary": summary, "summaryEmbedding": summary_embedding, "summarizedAt": _now()}},
    )


# ---------------------------------------------------------------------------
# 2d. Shared short-term (shift context)
# ---------------------------------------------------------------------------

def shift_recall(limit: int = SHIFT_LIMIT) -> List[Dict[str, Any]]:
    """All active shift blackboard entries for the current shift or plant-wide."""
    now = _now()
    shift_id = _current_shift_id()
    q = {
        "$and": [
            {"$or": [{"shift": shift_id}, {"shift": "any"}]},
            {"$or": [{"expiresAt": {"$gt": now}}, {"expiresAt": {"$exists": False}}]},
        ]
    }
    docs = list(shift_context().find(q).sort("createdAt", -1).limit(limit))
    return [_strip_vectors(d) for d in docs]


# ---------------------------------------------------------------------------
# 3a. Episodic memory
# ---------------------------------------------------------------------------

def episodic_recall(query_embedding: List[float], user_id: Optional[str] = None,
                    top_k: int = EPISODIC_TOP_K) -> List[Dict[str, Any]]:
    vs: Dict[str, Any] = {
        "index": "mem_vec",
        "path": "embedding",
        "queryVector": query_embedding,
        "numCandidates": max(50, top_k * 15),
        "limit": top_k,
    }
    if user_id:
        vs["filter"] = {"userId": user_id}
    pipeline = [
        {"$vectorSearch": vs},
        {"$project": {"embedding": 0, "score": {"$meta": "vectorSearchScore"}}},
    ]
    try:
        docs = list(memories().aggregate(pipeline))
    except Exception as e:
        logger.warning("episodic recall failed: %s", e)
        return []
    return [_strip_vectors(d) for d in docs]


def episodic_write(session_id: str, user_id: Optional[str], text: str,
                   entities: List[str], embedding: List[float]) -> str:
    doc_id = f"mem-{uuid.uuid4().hex[:12]}"
    doc = {
        "_id": doc_id,
        "kind": "episodic",
        "userId": user_id,
        "sessionId": session_id,
        "text": text,
        "entities": entities or [],
        "embedding": embedding,
        "createdAt": _now(),
        "source": "auto-extracted",
    }
    memories().insert_one(doc)
    return doc_id


# ---------------------------------------------------------------------------
# 3c. Procedural memory
# ---------------------------------------------------------------------------

def procedural_recall(query_embedding: List[float], asset_type: Optional[str] = None,
                      top_k: int = PROCEDURAL_TOP_K) -> List[Dict[str, Any]]:
    vs: Dict[str, Any] = {
        "index": "proc_vec",
        "path": "embedding",
        "queryVector": query_embedding,
        "numCandidates": max(50, top_k * 15),
        "limit": top_k,
    }
    if asset_type:
        vs["filter"] = {"appliesTo": asset_type}
    pipeline = [
        {"$vectorSearch": vs},
        {"$project": {"embedding": 0, "score": {"$meta": "vectorSearchScore"}}},
    ]
    try:
        docs = list(procedures().aggregate(pipeline))
    except Exception as e:
        logger.warning("procedural recall failed: %s", e)
        return []
    return [_strip_vectors(d) for d in docs]


def procedural_write(name: str, trigger: str, steps: List[str],
                     applies_to: List[str], embedding: List[float],
                     source: str = "auto-extracted") -> str:
    doc_id = f"proc-{uuid.uuid4().hex[:12]}"
    doc = {
        "_id": doc_id,
        "name": name,
        "trigger": trigger,
        "steps": steps,
        "appliesTo": applies_to or [],
        "embedding": embedding,
        "createdAt": _now(),
        "source": source,
        "usageCount": 0,
    }
    procedures().insert_one(doc)
    return doc_id


# ---------------------------------------------------------------------------
# 3d. Shared long-term (team memory)
# ---------------------------------------------------------------------------

def team_recall(query_embedding: List[float], top_k: int = TEAM_TOP_K) -> List[Dict[str, Any]]:
    pipeline = [
        {
            "$vectorSearch": {
                "index": "team_vec",
                "path": "embedding",
                "queryVector": query_embedding,
                "numCandidates": max(50, top_k * 15),
                "limit": top_k,
            }
        },
        {"$project": {"embedding": 0, "score": {"$meta": "vectorSearchScore"}}},
    ]
    try:
        docs = list(team_memory().aggregate(pipeline))
    except Exception as e:
        logger.warning("team recall failed: %s", e)
        return []
    return [_strip_vectors(d) for d in docs]


# ---------------------------------------------------------------------------
# Assembly — build the "memory bundle" that the chat orchestrator consumes
# ---------------------------------------------------------------------------

def assemble_memory_bundle(prompt: str, prompt_embedding: List[float],
                           session_id: str, user_id: Optional[str] = None) -> Dict[str, Any]:
    """Recall everything relevant to this turn. Returns a bundle used both to
    build the system prompt and to display in the memory panel.

    Timings are captured per layer so the UI can show latency contribution.
    """
    bundle: Dict[str, Any] = {
        "session": None,
        "shortTermShared": [],
        "episodic": [],
        "procedural": [],
        "longTermShared": [],
        "timings": {},
    }

    t0 = time.perf_counter()
    session = session_load(session_id)
    bundle["session"] = {
        "sessionId": session_id,
        "priorTurns": len(session.get("messages", [])),
        "hasSummary": bool(session.get("summary")),
        "turnCount": session.get("turnCount", 0),
    }
    bundle["_sessionRaw"] = session  # kept private for the orchestrator
    bundle["timings"]["session"] = int((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    bundle["shortTermShared"] = shift_recall()
    bundle["timings"]["shortTermShared"] = int((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    bundle["episodic"] = episodic_recall(prompt_embedding, user_id=user_id)
    bundle["timings"]["episodic"] = int((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    bundle["procedural"] = procedural_recall(prompt_embedding)
    bundle["timings"]["procedural"] = int((time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    bundle["longTermShared"] = team_recall(prompt_embedding)
    bundle["timings"]["longTermShared"] = int((time.perf_counter() - t0) * 1000)

    return bundle


def format_memory_for_prompt(bundle: Dict[str, Any]) -> str:
    """Render the memory bundle as a text block to inject into the system prompt."""
    parts: List[str] = []

    st = bundle.get("shortTermShared") or []
    if st:
        parts.append("Current shift blackboard:")
        for m in st:
            parts.append(f"  - [{m.get('scope', 'plant')}] {m.get('text', '')}")

    ep = bundle.get("episodic") or []
    if ep:
        parts.append("\nRelevant episodic memories (past interactions):")
        for m in ep:
            score = m.get("score", 0.0)
            parts.append(f"  - (score={score:.2f}) {m.get('text', '')}")

    pr = bundle.get("procedural") or []
    if pr:
        parts.append("\nApplicable procedures / playbooks:")
        for p in pr:
            score = p.get("score", 0.0)
            name = p.get("name", "")
            trigger = p.get("trigger", "")
            steps = p.get("steps", [])
            parts.append(f"  - {name} (score={score:.2f}) — trigger: {trigger}")
            for i, s in enumerate(steps[:5], 1):
                parts.append(f"      {i}. {s}")

    lt = bundle.get("longTermShared") or []
    if lt:
        parts.append("\nInstitutional / team knowledge:")
        for m in lt:
            score = m.get("score", 0.0)
            parts.append(f"  - (score={score:.2f}) {m.get('text', '')}")

    if not parts:
        return ""

    return "=== Memory context (recalled from MongoDB Atlas) ===\n" + "\n".join(parts) + "\n===\n"


# ---------------------------------------------------------------------------
# Automatic extraction — episodic + procedural
# ---------------------------------------------------------------------------

# We pass this to Bedrock as a *separate*, lightweight call after each turn.
EXTRACTION_SYSTEM = """You are the memory extractor for the Leafy Factory copilot.
Given a user→assistant exchange plus the tool calls that were made, decide whether
anything durable is worth committing to long-term memory.

Return ONLY a JSON object with these keys (both may be null):

{
  "episodic": null OR {
    "text": "one-sentence factual statement in past tense",
    "entities": ["asset ids, line ids, user ids, product ids referenced"]
  },
  "procedural": null OR {
    "name": "short kebab-case name",
    "trigger": "the condition or symptom that this playbook applies to",
    "steps": ["short imperative step 1", "step 2", "..."],
    "appliesTo": ["asset types, e.g. welding_robot, paint_booth"]
  }
}

Rules:
- Save episodic when the exchange records a specific one-time event, decision,
  preference, or observation ("Diaz confirmed WELD-A12 bearing swap will happen at 22:00").
- Save procedural when the exchange reveals a repeatable pattern
  ("when axis-2 vibration slope > 0.03 for 5 days on a FANUC welder, open WO for
  bearing kit and schedule at next changeover").
- If the exchange is only a lookup or Q&A with no new durable content, return
  {"episodic": null, "procedural": null}.
- Never include vectors or verbose telemetry in the output.
- Never save PII or credentials.
"""


def build_extractor_prompt(user_text: str, assistant_text: str,
                           tool_trace: List[Dict[str, Any]]) -> str:
    trimmed_trace = []
    for t in tool_trace[:6]:
        trimmed_trace.append({
            "name": t.get("name"),
            "input": t.get("input"),
        })
    return (
        f"User said:\n{user_text}\n\n"
        f"Assistant answered:\n{assistant_text}\n\n"
        f"Tool calls made this turn:\n{json.dumps(trimmed_trace, default=str)[:1500]}\n\n"
        "Decide what (if anything) to remember. Return the JSON only."
    )


def parse_extractor_output(text: str) -> Dict[str, Any]:
    """Parse the extractor's JSON output, tolerating fenced code blocks and trailing prose."""
    if not text:
        return {"episodic": None, "procedural": None}
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        cleaned = cleaned.rsplit("```", 1)[0].strip()
    # Trim to the first {...} balanced block.
    start = cleaned.find("{")
    if start < 0:
        return {"episodic": None, "procedural": None}
    depth = 0
    end = -1
    for i in range(start, len(cleaned)):
        c = cleaned[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end < 0:
        return {"episodic": None, "procedural": None}
    try:
        return json.loads(cleaned[start:end + 1])
    except Exception:
        return {"episodic": None, "procedural": None}


def apply_extraction(session_id: str, user_id: Optional[str],
                     user_text: str, extraction: Dict[str, Any]) -> Dict[str, Any]:
    """Persist any episodic / procedural facts. Returns what was saved."""
    saved = {"episodic": None, "procedural": None}
    ep = extraction.get("episodic")
    if ep and isinstance(ep, dict) and ep.get("text"):
        try:
            emb = embed_one(ep["text"], input_type="document")
            mem_id = episodic_write(
                session_id=session_id,
                user_id=user_id,
                text=ep["text"],
                entities=ep.get("entities") or [],
                embedding=emb,
            )
            saved["episodic"] = {"id": mem_id, "text": ep["text"]}
        except Exception as e:
            logger.warning("episodic write failed: %s", e)

    pr = extraction.get("procedural")
    if pr and isinstance(pr, dict) and pr.get("name") and pr.get("trigger"):
        try:
            # Build a compact text to embed against future queries.
            steps = pr.get("steps") or []
            embed_text = (
                f"{pr['name']}: when {pr['trigger']}. "
                f"Steps: {'; '.join(steps)}. "
                f"Applies to: {', '.join(pr.get('appliesTo') or []) or 'any'}"
            )
            emb = embed_one(embed_text, input_type="document")
            proc_id = procedural_write(
                name=pr["name"],
                trigger=pr["trigger"],
                steps=steps,
                applies_to=pr.get("appliesTo") or [],
                embedding=emb,
                source="auto-extracted",
            )
            saved["procedural"] = {"id": proc_id, "name": pr["name"], "trigger": pr["trigger"]}
        except Exception as e:
            logger.warning("procedural write failed: %s", e)

    return saved


# ---------------------------------------------------------------------------
# Public snapshot for the memory browser UI
# ---------------------------------------------------------------------------

def browser_snapshot(limit: int = 25) -> Dict[str, Any]:
    """Return a compact snapshot of every memory collection for the UI panel."""
    now = _now()

    sess = list(chat_sessions().find({}, {"messages": {"$slice": -1}}).sort("updatedAt", -1).limit(limit))
    for s in sess:
        # Trim message text for display
        for m in s.get("messages", []):
            if isinstance(m, dict):
                if isinstance(m.get("userMessage"), dict):
                    m["userMessage"] = {"text": (m["userMessage"].get("text") or "")[:120]}
                if isinstance(m.get("assistantMessage"), dict):
                    m["assistantMessage"] = {"text": (m["assistantMessage"].get("text") or "")[:180]}
                m.pop("toolTrace", None)

    cache = list(semantic_cache().find({}, {"embedding": 0}).sort("createdAt", -1).limit(limit))
    mems = list(memories().find({}, {"embedding": 0}).sort("createdAt", -1).limit(limit))
    procs = list(procedures().find({}, {"embedding": 0}).sort("createdAt", -1).limit(limit))
    shift = list(shift_context().find({}, {"embedding": 0}).sort("createdAt", -1).limit(limit))
    team = list(team_memory().find({}, {"embedding": 0}).sort("createdAt", -1).limit(limit))

    return {
        "generatedAt": now,
        "counts": {
            "chat_sessions": chat_sessions().estimated_document_count(),
            "semantic_cache": semantic_cache().estimated_document_count(),
            "memories": memories().estimated_document_count(),
            "procedures": procedures().estimated_document_count(),
            "shift_context": shift_context().estimated_document_count(),
            "team_memory": team_memory().estimated_document_count(),
        },
        "chat_sessions": sess,
        "semantic_cache": cache,
        "memories": mems,
        "procedures": procs,
        "shift_context": shift,
        "team_memory": team,
    }
