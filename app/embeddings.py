"""Embedding client for the Leafy Digital Twin.

Calls MongoDB's hosted Voyage AI endpoint at https://ai.mongodb.com/v1/embeddings
(OpenAI-compatible JSON shape). Authentication is via a bearer token in the
MONGODB_AI_KEY environment variable.

Why this exists instead of `voyageai` SDK calls:
  * We don't want a Voyage API key in the demo environment.
  * The MongoDB-hosted endpoint already provisions Voyage `voyage-4-large`
    for Atlas customers, so the embedding service follows the data.
"""

from __future__ import annotations

import os
from typing import Iterable, List

import requests


ENDPOINT = os.environ.get(
    "MONGODB_AI_EMBED_URL", "https://ai.mongodb.com/v1/embeddings"
)
MODEL = os.environ.get("VOYAGE_EMBED_MODEL", "voyage-4-large")


class EmbedError(RuntimeError):
    pass


def _auth_headers() -> dict:
    key = os.environ.get("MONGODB_AI_KEY", "").strip()
    if not key:
        raise EmbedError(
            "MONGODB_AI_KEY is not set. Get a key from your MongoDB AI Gateway / Atlas "
            "and put it in app/.env."
        )
    return {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


def embed(texts: Iterable[str], input_type: str = "document") -> List[List[float]]:
    """Embed a small batch of texts. `input_type` is 'document' at ingest, 'query'
    at retrieval. The OpenAI-compatible API takes it as an extra field; Voyage
    on Atlas honors it if present."""
    items = [t for t in texts if isinstance(t, str) and t.strip()]
    if not items:
        return []

    payload = {
        "model": MODEL,
        "input": items,
        "input_type": input_type,
    }
    try:
        r = requests.post(ENDPOINT, headers=_auth_headers(), json=payload, timeout=60)
    except requests.RequestException as e:
        raise EmbedError(f"network error calling {ENDPOINT}: {e}") from e

    if r.status_code >= 400:
        raise EmbedError(f"{ENDPOINT} -> HTTP {r.status_code}: {r.text[:400]}")

    try:
        data = r.json()
    except ValueError as e:
        raise EmbedError(f"non-JSON response from {ENDPOINT}: {e}") from e

    # OpenAI-shape: {"data": [{"embedding": [...]}, ...]}
    if "data" in data and isinstance(data["data"], list):
        return [d.get("embedding") for d in data["data"]]
    # Voyage-shape fallback: {"embeddings": [[...], [...]]}
    if "embeddings" in data:
        return data["embeddings"]
    raise EmbedError(f"unrecognized response shape: {list(data)[:5]}")


def embed_one(text: str, input_type: str = "query") -> List[float]:
    out = embed([text], input_type=input_type)
    if not out:
        raise EmbedError("empty embedding result")
    return out[0]
