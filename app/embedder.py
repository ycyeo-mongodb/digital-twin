"""Generate embeddings for the knowledge corpus + event summaries + memory layers
by calling the MongoDB AI Gateway (https://ai.mongodb.com/v1/embeddings) which
serves Voyage AI `voyage-4-large` to Atlas customers.

Run after `seed.py`:

    python embedder.py
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable, Dict, List, Tuple

from dotenv import load_dotenv

load_dotenv()

from db import events, get_client, knowledge, procedures, team_memory
from embeddings import embed, MODEL

BATCH = 16


def _flush(coll, batch: List[Tuple[str, str]], target_field: str) -> int:
    ids = [b[0] for b in batch]
    texts = [b[1] for b in batch]
    vectors = embed(texts, input_type="document")
    if len(vectors) != len(ids):
        raise RuntimeError(
            f"embedding count mismatch ({len(vectors)} vs {len(ids)})"
        )
    for _id, vec in zip(ids, vectors):
        coll.update_one(
            {"_id": _id},
            {"$set": {target_field: vec, "embeddingModel": MODEL}},
        )
    return len(ids)


def _embed_collection(label: str, coll, target_field: str,
                      text_builder: Callable[[Dict[str, Any]], str],
                      projection: Dict[str, int]) -> int:
    """Embed docs in `coll` that don't yet have `target_field`.

    text_builder receives the mongo doc and returns the text to embed (or ''
    to skip that doc).
    """
    cursor = coll.find({target_field: {"$exists": False}}, projection)
    batch: List[Tuple[str, str]] = []
    total = 0
    for doc in cursor:
        text = text_builder(doc) or ""
        if not text.strip():
            continue
        batch.append((doc["_id"], text))
        if len(batch) >= BATCH:
            total += _flush(coll, batch, target_field)
            batch.clear()
            print(f"  {label}: {total} embedded...")
            time.sleep(0.2)
    if batch:
        total += _flush(coll, batch, target_field)
    return total


# ---------------------------------------------------------------------------
# Text builders — how each collection is serialised for embedding
# ---------------------------------------------------------------------------

def _kb_text(doc: Dict[str, Any]) -> str:
    text = doc.get("text") or doc.get("summary") or ""
    title = doc.get("title", "")
    section = doc.get("section", "")
    head = " | ".join(s for s in (title, section) if s)
    return f"{head}\n\n{text}" if head else text


def _event_text(doc: Dict[str, Any]) -> str:
    return doc.get("summary", "")


def _procedure_text(doc: Dict[str, Any]) -> str:
    name = doc.get("name", "")
    trigger = doc.get("trigger", "")
    steps = doc.get("steps", []) or []
    applies = doc.get("appliesTo", []) or []
    return (
        f"{name}: when {trigger}. "
        f"Steps: {'; '.join(steps)}. "
        f"Applies to: {', '.join(applies) if applies else 'any'}"
    )


def _team_text(doc: Dict[str, Any]) -> str:
    return doc.get("text", "")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    print("Connecting to MongoDB...")
    try:
        get_client().admin.command("ping")
    except Exception as e:
        print(f"  FAIL: {e}")
        return 1

    print(f"Embedding via MongoDB AI Gateway (model: {MODEL})")
    print()

    plan = [
        ("knowledge", knowledge(), "vector",
         _kb_text, {"text": 1, "title": 1, "section": 1, "summary": 1}),
        ("events (incident summaries)", events(), "embedding",
         _event_text, {"summary": 1}),
        ("procedures (procedural memory)", procedures(), "embedding",
         _procedure_text, {"name": 1, "trigger": 1, "steps": 1, "appliesTo": 1}),
        ("team_memory (long-term shared)", team_memory(), "embedding",
         _team_text, {"text": 1}),
    ]

    grand_total = 0
    for label, coll, field, builder, proj in plan:
        print(f"Embedding {label}...")
        try:
            n = _embed_collection(label, coll, field, builder, proj)
        except Exception as e:
            print(f"  FAIL: {e}")
            return 2
        print(f"  {label}: {n} embedded")
        grand_total += n
        print()

    print(f"Done. Total documents embedded this run: {grand_total}")
    print()
    print("Vector indexes required (created by db.ensure_search_indexes() during seed):")
    print("  - knowledge.vector      -> kb_vec")
    print("  - events.embedding      -> evt_vec")
    print("  - procedures.embedding  -> proc_vec")
    print("  - team_memory.embedding -> team_vec")
    print("  - semantic_cache.embedding -> cache_vec (populated at runtime)")
    print("  - memories.embedding    -> mem_vec (populated at runtime)")
    print("  - chat_sessions.summaryEmbedding -> session_vec (populated at runtime)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
