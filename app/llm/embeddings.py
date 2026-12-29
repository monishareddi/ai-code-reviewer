from typing import Protocol

import httpx

from app.config import Settings
from app.llm.base import LLMError

BATCH = 64
TIMEOUT = httpx.Timeout(60, connect=10)


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAIEmbedder:
    url = "https://api.openai.com/v1/embeddings"

    def __init__(self, api_key: str, model: str = "text-embedding-3-small", http: httpx.Client | None = None):
        self.api_key = api_key
        self.model = model
        self.http = http or httpx.Client(timeout=TIMEOUT)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            resp = self.http.post(
                self.url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "input": texts[i : i + BATCH]},
            )
            if resp.status_code >= 400:
                raise LLMError(f"openai embeddings error {resp.status_code}: {resp.text[:300]}")
            rows = sorted(resp.json()["data"], key=lambda d: d["index"])
            out.extend(r["embedding"] for r in rows)
        return out


class GeminiEmbedder:
    base = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, api_key: str, model: str, http: httpx.Client | None = None):
        self.api_key = api_key
        self.model = model
        self.http = http or httpx.Client(timeout=TIMEOUT)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            requests = [
                {"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}}
                for t in texts[i : i + BATCH]
            ]
            resp = self.http.post(
                f"{self.base}/{self.model}:batchEmbedContents",
                headers={"x-goog-api-key": self.api_key},
                json={"requests": requests},
            )
            if resp.status_code >= 400:
                raise LLMError(f"gemini embeddings error {resp.status_code}: {resp.text[:300]}")
            out.extend(e["values"] for e in resp.json()["embeddings"])
        return out


def make_embedder(settings: Settings, http: httpx.Client | None = None) -> Embedder | None:
    provider = settings.embedding_provider.strip().lower()
    if not provider:
        return None

    key = settings.embedding_api_key
    if not key and provider == settings.llm_provider.strip().lower():
        key = settings.llm_api_key
    if not key:
        raise ValueError("EMBEDDING_API_KEY is not set")

    if provider == "openai":
        return OpenAIEmbedder(key, settings.embedding_model or "text-embedding-3-small", http)
    if provider == "gemini":
        if not settings.embedding_model:
            raise ValueError("set EMBEDDING_MODEL for gemini embeddings")
        return GeminiEmbedder(key, settings.embedding_model, http)
    raise ValueError(f"unknown EMBEDDING_PROVIDER '{settings.embedding_provider}' (use openai or gemini)")
