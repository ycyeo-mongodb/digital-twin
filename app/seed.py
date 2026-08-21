"""Seed Leafy Digital Twin MongoDB collections from samples/*.json.

Run once after creating the Atlas cluster:

    python seed.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from db import (  # noqa: E402  (imports after load_dotenv)
    ensure_indexes,
    ensure_search_indexes,
    events,
    get_client,
    knowledge,
    procedures,
    production,
    shift_context,
    team_memory,
    twins,
    work_orders,
)


SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


def _load(name: str) -> list:
    path = SAMPLES_DIR / name
    if not path.exists():
        print(f"  ! missing {path}")
        return []
    with path.open() as f:
        return json.load(f)


def _coerce_datetimes(doc: dict) -> dict:
    """Convert ISO strings in known date fields to datetime objects so TTL indexes work."""
    for k in ("createdAt", "expiresAt", "lastHitAt", "updatedAt", "summarizedAt"):
        v = doc.get(k)
        if isinstance(v, str):
            try:
                doc[k] = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                pass
    return doc


def upsert_by_id(collection, docs: list) -> int:
    n = 0
    for d in docs:
        if "_id" not in d:
            continue
        d = _coerce_datetimes(d)
        collection.replace_one({"_id": d["_id"]}, d, upsert=True)
        n += 1
    return n


def main() -> int:
    print(f"Connecting to MongoDB...")
    try:
        get_client().admin.command("ping")
    except Exception as e:
        print(f"  FAIL: {e}")
        return 1

    print("Ensuring collections + indexes...")
    ensure_indexes()

    print("Seeding twins...")
    n = upsert_by_id(twins(), _load("twins.json"))
    print(f"  twins:          {n}")

    print("Seeding events (current + historical incidents)...")
    n = upsert_by_id(events(), _load("events.json"))
    print(f"  events:         {n}")

    print("Seeding work_orders...")
    n = upsert_by_id(work_orders(), _load("work_orders.json"))
    print(f"  work_orders:    {n}")

    print("Seeding production batches...")
    n = upsert_by_id(production(), _load("production.json"))
    print(f"  production:     {n}")

    print("Seeding knowledge (text only - run embedder.py to vectorize)...")
    n = upsert_by_id(knowledge(), _load("knowledge.json"))
    print(f"  knowledge:      {n}")

    # ----- Memory layers (short-term shared, long-term shared, procedural) -----
    print()
    print("Seeding memory layers...")

    print("  procedures (procedural memory) - text only, embedder.py will vectorize...")
    n = upsert_by_id(procedures(), _load("procedures.json"))
    print(f"    procedures:   {n}")

    print("  team_memory (long-term shared) - text only...")
    n = upsert_by_id(team_memory(), _load("team_memory.json"))
    print(f"    team_memory:  {n}")

    print("  shift_context (short-term shared) - no embeddings needed...")
    n = upsert_by_id(shift_context(), _load("shift_context.json"))
    print(f"    shift_context: {n}")

    print()
    print("Requesting Atlas Vector Search indexes...")
    status = ensure_search_indexes()
    for created in status["created"]:
        print(f"  + created:  {created}")
    for skipped in status["skipped"]:
        print(f"  = existing: {skipped}")
    for err in status["errors"]:
        print(f"  ! error:    {err}")

    print()
    print("Seed complete.")
    print("Next steps:")
    print("  1) python embedder.py        # generate voyage-4-large embeddings for all vector-indexed collections")
    print("  2) Wait for vector indexes to show READY in Atlas UI (usually 1-3 min)")
    print("  3) python simulator.py &     # start the telemetry simulator")
    print("  4) uvicorn app:app --reload  # serve the UI")
    return 0


if __name__ == "__main__":
    sys.exit(main())
