"""Chunking with overlap and the optional OpenAI-compatible answer model."""
import pytest

from app.core.config import settings
from app.services.rag import providers
from app.services.rag.chunker import chunk_document_tokens
from app.services.rag.providers import (
    LocalOllamaGenerator,
    OpenAICompatibleGenerator,
    get_default_generator_provider,
    normalize_citations,
)

pytestmark = pytest.mark.asyncio

CHUNKS = [{"chunk_text": "The nightly hotel limit is AED 750 in Dubai and Abu Dhabi."}]


def words(n):
    return [{"text": f"w{i}"} for i in range(n)]


async def test_neighbouring_chunks_overlap_and_no_fragment_is_left_alone():
    chunks = chunk_document_tokens(words(180), target_chunk_tokens=100, overlap=25)
    assert [c["chunk_text"].split()[0] for c in chunks] == ["w0", "w75", "w150"]
    for n in range(101, 400):
        last = chunk_document_tokens(words(n), target_chunk_tokens=100, overlap=25)[-1]
        assert last["chunk_text"].endswith(f"w{n - 1}") and last["token_count"] > 25


async def test_ollama_stays_the_default(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "ollama")
    assert isinstance(get_default_generator_provider(), LocalOllamaGenerator)


def api_generator(monkeypatch, allowed_hosts):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai_compatible")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.example-llm.com/openai/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "some-model")
    monkeypatch.setattr(settings, "LLM_API_KEY", "k")
    monkeypatch.setattr(settings, "LLM_ALLOWED_HOSTS", allowed_hosts)
    gen = get_default_generator_provider()
    assert isinstance(gen, OpenAICompatibleGenerator)
    return gen


class FakeResponse:
    status_code = 200

    def __init__(self, content):
        self._content = content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def fake_client(content, calls):
    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append(url)
            return FakeResponse(content)

    return Client


async def test_outside_host_is_not_contacted_unless_allowlisted(monkeypatch):
    calls = []
    monkeypatch.setattr(providers.httpx, "AsyncClient", fake_client("AED 750 [1]", calls))
    gen = api_generator(monkeypatch, "")
    result = await gen.generate_async("hotel limit?", CHUNKS)
    assert calls == [] and result["generator"] == "extractive"


async def test_allowlisted_host_answers_with_plain_citations(monkeypatch):
    calls = []
    monkeypatch.setattr(providers.httpx, "AsyncClient", fake_client("The limit is AED 750 per night. 【1】", calls))
    gen = api_generator(monkeypatch, "api.example-llm.com")
    result = await gen.generate_async("hotel limit?", CHUNKS)
    assert calls and result["answer"] == "The limit is AED 750 per night. [1]"
    assert result["generator"] == "api/some-model"


async def test_invented_number_is_rejected(monkeypatch):
    monkeypatch.setattr(providers.httpx, "AsyncClient", fake_client("The limit is AED 900 [1]", []))
    gen = api_generator(monkeypatch, "api.example-llm.com")
    result = await gen.generate_async("hotel limit?", CHUNKS)
    assert result["generator"] == "extractive"


async def test_citation_forms():
    assert normalize_citations("see 【2】 and [1†L3]") == "see [2] and [1]"
