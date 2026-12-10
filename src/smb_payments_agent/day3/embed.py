"""Embeddings: turn text into vectors whose distance reflects meaning.

Configured in .env (falls back to the LLM_* settings):
    EMBED_MODEL=gemini-embedding-001   EMBED_DIM=768
    EMBED_API_KEY / EMBED_BASE_URL     (optional, default to LLM_API_KEY / LLM_BASE_URL)
The SAME model and dimension must be used for ingest and for queries.
"""
import os

from dotenv import load_dotenv
from openai import BadRequestError, OpenAI

load_dotenv()

EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = int(os.getenv("EMBED_DIM", "768"))
_client = OpenAI(
    api_key=os.getenv("EMBED_API_KEY") or os.environ["LLM_API_KEY"],
    base_url=os.getenv("EMBED_BASE_URL") or os.environ["LLM_BASE_URL"],
    timeout=60,
)


def embed(texts: list[str], batch_size: int = 50) -> list[list[float]]:
    vectors: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        try:
            # Ask for a smaller vector (Gemini's default is 3072).
            resp = _client.embeddings.create(model=EMBED_MODEL, input=batch, dimensions=EMBED_DIM)
        except BadRequestError:
            # Some providers (e.g. Ollama) reject `dimensions`; their size is fixed.
            resp = _client.embeddings.create(model=EMBED_MODEL, input=batch)
        vectors.extend(d.embedding for d in resp.data)

    if vectors and len(vectors[0]) != EMBED_DIM:
        raise ValueError(
            f"{EMBED_MODEL} returned {len(vectors[0])}-dim vectors but EMBED_DIM={EMBED_DIM}. "
            f"Set EMBED_DIM={len(vectors[0])} in .env and re-run ingest."
        )
    return vectors


def to_pgvector(vec: list[float]) -> str:
    """psycopg sends this string; SQL casts it with ::vector."""
    return "[" + ",".join(f"{x:.7f}" for x in vec) + "]"
