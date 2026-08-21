"""MongoDB Atlas client + collection helpers for Leafy Digital Twin."""

import os
from typing import Optional

# Register the driver command listener BEFORE any MongoClient is created,
# so every driver command flowing through this process is captured for the
# "MongoDB Live Query Dissector" panel.
import driver_monitor  # noqa: F401  (side-effect: installs listener)

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import OperationFailure, PyMongoError
from pymongo.operations import SearchIndexModel


_client: Optional[MongoClient] = None
_db: Optional[Database] = None


def get_client() -> MongoClient:
    global _client
    if _client is None:
        uri = os.environ.get("MONGODB_URI")
        if not uri:
            raise RuntimeError("MONGODB_URI is not set. Copy .env.example to .env and fill it in.")
        _client = MongoClient(uri, serverSelectionTimeoutMS=8000, appname="leafy-digital-twin")
    return _client


def get_db() -> Database:
    global _db
    if _db is None:
        name = os.environ.get("MONGODB_DB", "leafy_factory")
        _db = get_client()[name]
    return _db


# ---------------------------------------------------------------------------
# Existing collections (twin, telemetry, RAG, entity state)
# ---------------------------------------------------------------------------

def twins() -> Collection:
    return get_db()["twins"]


def telemetry_ts() -> Collection:
    return get_db()["telemetry_ts"]


def events() -> Collection:
    return get_db()["events"]


def work_orders() -> Collection:
    return get_db()["work_orders"]


def knowledge() -> Collection:
    return get_db()["knowledge"]


def production() -> Collection:
    return get_db()["production"]


def chat_audit() -> Collection:
    return get_db()["chat_audit"]


# ---------------------------------------------------------------------------
# NEW: Memory-layer collections
#
#   Layer                    Collection
#   ─────────────────────────────────────────────
#   Session / checkpoint     chat_sessions
#   Semantic cache           semantic_cache
#   Episodic (long-term)     memories
#   Procedural (long-term)   procedures
#   Shared short-term        shift_context
#   Shared long-term         team_memory
# ---------------------------------------------------------------------------

def chat_sessions() -> Collection:
    return get_db()["chat_sessions"]


def semantic_cache() -> Collection:
    return get_db()["semantic_cache"]


def memories() -> Collection:
    return get_db()["memories"]


def procedures() -> Collection:
    return get_db()["procedures"]


def shift_context() -> Collection:
    return get_db()["shift_context"]


def team_memory() -> Collection:
    return get_db()["team_memory"]


def engineering_manuals() -> Collection:
    """Detailed OEM engineering manuals (chunked, embedded, filterable by asset)."""
    return get_db()["engineering_manuals"]


# ---------------------------------------------------------------------------
# Indexes
# ---------------------------------------------------------------------------

def ensure_indexes() -> None:
    """Create non-vector indexes. Vector Search indexes are created via
    ensure_search_indexes() because they are managed by the Atlas Search service."""
    db = get_db()

    # Time-series collection (idempotent)
    if "telemetry_ts" not in db.list_collection_names():
        db.create_collection(
            "telemetry_ts",
            timeseries={
                "timeField": "ts",
                "metaField": "asset",
                "granularity": "seconds",
            },
            expireAfterSeconds=60 * 60 * 24 * 90,
        )

    twins().create_index([("line", ASCENDING), ("predictedRisk.score", DESCENDING)])
    twins().create_index([("type", ASCENDING), ("currentState.status", ASCENDING)])
    events().create_index([("status", ASCENDING), ("severity", ASCENDING), ("ts", DESCENDING)])
    events().create_index([("assetId", ASCENDING), ("ts", DESCENDING)])
    work_orders().create_index([("assetId", ASCENDING), ("status", ASCENDING)])
    knowledge().create_index([("assetTypes", ASCENDING), ("source", ASCENDING)])
    chat_audit().create_index([("sessionId", ASCENDING), ("ts", ASCENDING)])

    # Memory-layer indexes
    chat_sessions().create_index([("updatedAt", DESCENDING)])
    chat_sessions().create_index([("userId", ASCENDING), ("updatedAt", DESCENDING)])

    # Semantic cache: TTL on expiresAt so entries auto-purge after 24h.
    try:
        semantic_cache().create_index("expiresAt", expireAfterSeconds=0)
    except OperationFailure:
        pass
    semantic_cache().create_index([("hits", DESCENDING)])

    memories().create_index([("userId", ASCENDING), ("createdAt", DESCENDING)])
    memories().create_index([("entities", ASCENDING)])

    procedures().create_index([("appliesTo", ASCENDING)])
    procedures().create_index([("source", ASCENDING)])

    # Shift context: TTL on expiresAt so shift blackboard auto-clears at shift end.
    try:
        shift_context().create_index("expiresAt", expireAfterSeconds=0)
    except OperationFailure:
        pass
    shift_context().create_index([("shift", ASCENDING), ("scope", ASCENDING)])

    team_memory().create_index([("scope", ASCENDING)])

    engineering_manuals().create_index([("assetTypes", ASCENDING)])
    engineering_manuals().create_index([("manualId", ASCENDING), ("page", ASCENDING)])
    engineering_manuals().create_index([("topics", ASCENDING)])


# ---------------------------------------------------------------------------
# Vector Search index definitions (Atlas Search service)
# ---------------------------------------------------------------------------

# Each entry: (collection, index_name, definition)
_VECTOR_INDEXES = [
    (
        "knowledge",
        "kb_vec",
        {
            "fields": [
                {"type": "vector", "path": "vector", "numDimensions": 1024, "similarity": "cosine"},
                {"type": "filter", "path": "assetTypes"},
                {"type": "filter", "path": "source"},
            ]
        },
    ),
    (
        "events",
        "evt_vec",
        {
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine"},
            ]
        },
    ),
    (
        "semantic_cache",
        "cache_vec",
        {
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine"},
            ]
        },
    ),
    (
        "memories",
        "mem_vec",
        {
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine"},
                {"type": "filter", "path": "userId"},
                {"type": "filter", "path": "kind"},
            ]
        },
    ),
    (
        "procedures",
        "proc_vec",
        {
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine"},
                {"type": "filter", "path": "appliesTo"},
            ]
        },
    ),
    (
        "team_memory",
        "team_vec",
        {
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine"},
                {"type": "filter", "path": "scope"},
            ]
        },
    ),
    (
        "chat_sessions",
        "session_vec",
        {
            "fields": [
                {"type": "vector", "path": "summaryEmbedding", "numDimensions": 1024, "similarity": "cosine"},
            ]
        },
    ),
    (
        "engineering_manuals",
        "manual_vec",
        {
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 1024, "similarity": "cosine"},
                {"type": "filter", "path": "assetTypes"},
                {"type": "filter", "path": "manualId"},
                {"type": "filter", "path": "topics"},
            ]
        },
    ),
]


def _existing_search_index(coll: Collection, name: str) -> bool:
    try:
        for idx in coll.list_search_indexes():
            if idx.get("name") == name:
                return True
    except PyMongoError:
        pass
    return False


def ensure_search_indexes() -> dict:
    """Create Atlas Vector Search indexes for RAG + memory collections.

    Idempotent: skips indexes that already exist. Returns a status dict.
    Note: index creation is asynchronous — indexes will show as 'BUILDING' first
    then transition to 'READY'. This function returns immediately after requesting.
    """
    db = get_db()
    status = {"created": [], "skipped": [], "errors": []}
    for coll_name, idx_name, definition in _VECTOR_INDEXES:
        coll = db[coll_name]
        if _existing_search_index(coll, idx_name):
            status["skipped"].append(f"{coll_name}.{idx_name}")
            continue
        try:
            coll.create_search_index(
                model=SearchIndexModel(
                    definition=definition,
                    name=idx_name,
                    type="vectorSearch",
                )
            )
            status["created"].append(f"{coll_name}.{idx_name}")
        except PyMongoError as e:
            status["errors"].append(f"{coll_name}.{idx_name}: {e}")
    return status
