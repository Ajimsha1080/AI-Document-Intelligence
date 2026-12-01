"""
Downloads the embedding model once, so search works offline afterwards.

    python scripts/download_models.py

Saves to FASTEMBED_CACHE_DIR, or backend/data/fastembed, where the server looks by default.
"""
import os

from fastembed import TextEmbedding

MODEL = os.environ.get("DOCS_EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
cache = os.environ.get("FASTEMBED_CACHE_DIR") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "fastembed"
)

os.makedirs(cache, exist_ok=True)
vector = next(iter(TextEmbedding(model_name=MODEL, cache_dir=cache).embed(["check"])))
print(f"{MODEL} ready in {cache} ({len(vector)} dimensions)")
