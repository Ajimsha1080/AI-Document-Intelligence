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


def line(y, *texts):
    return [{"text": t, "box": {"x": 0.05 + i * 0.05, "y": y, "width": 0.04, "height": 0.02}} for i, t in enumerate(texts)]


async def test_table_rows_are_never_cut_and_every_chunk_keeps_the_header():
    tokens = line(0.02, "Item", "|", "Price")
    for r in range(60):
        tokens += line(0.05 + r * 0.015, f"QT-{r}", "|", str(100 + r))
    chunks = chunk_document_tokens(tokens, target_chunk_tokens=30, overlap=6)
    assert len(chunks) > 3
    for c in chunks:
        assert c["chunk_text"].startswith("Item | Price")
        body = c["chunk_text"].split()
        assert len(body) % 3 == 0  # whole rows of three words only
    assert "QT-59 | 159" in chunks[-1]["chunk_text"]


async def test_spreadsheet_shows_real_sheet_name_and_repeats_header_on_each_page():
    import io
    import zipfile
    from app.services.document_text_extractor import extract_structured_pages_text

    rows = "".join(
        f'<row r="{i}"><c r="A{i}" t="inlineStr"><is><t>{"Code" if i == 1 else f"X{i}"}</t></is></c>'
        f'<c r="B{i}" t="inlineStr"><is><t>{"Price" if i == 1 else i}</t></is></c></row>'
        for i in range(1, 101)
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>')
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   '<sheets><sheet name="Prices 2026" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{rows}</sheetData></worksheet>')
    pages = extract_structured_pages_text(buf.getvalue(), filename="prices.xlsx")
    assert len(pages) > 1
    for page in pages:
        assert page.startswith("=== Sheet: Prices 2026 ===") and "Code | Price" in page


async def test_sources_are_only_the_cited_ones_renumbered_in_order():
    from app.services.rag.rag_service import cited_only, renumber

    citations = [{"chunk_id": str(i)} for i in range(1, 7)]
    mapping = cited_only("Fee AED 18,250 [4]; notice 60 days [2][4].", citations)
    assert [citations[old - 1]["chunk_id"] for old in mapping] == ["2", "4"]
    assert renumber("Fee AED 18,250 [4]; notice 60 days [2][4].", mapping) == "Fee AED 18,250 [2]; notice 60 days [1][2]."
    assert cited_only("no citation at all", citations) == {}  # extractive answers keep every source
    assert cited_only("out of range [9]", citations) == {}


async def test_same_file_twice_is_refused_unless_the_first_was_rejected(api):
    first = await api.upload(api.admin, "policy.txt", b"Hotel limit AED 750 per night.")
    assert first.status_code == 201, first.text
    again = await api.upload(api.admin, "copy of policy.txt", b"Hotel limit AED 750 per night.")
    assert again.status_code == 409
    assert again.json()["detail"]["existing_document_id"] == first.json()["id"]
    assert (await api.upload(api.admin, "other.txt", b"Hotel limit AED 900 per night.")).status_code == 201

    from app.models.document import Document

    async with api.Session() as db:
        (await db.get(Document, first.json()["id"])).status = "rejected"
        await db.commit()
    assert (await api.upload(api.admin, "policy.txt", b"Hotel limit AED 750 per night.")).status_code == 201


async def test_duplicates_are_checked_per_workspace(api):
    other = await api.tenant("otherco")
    assert (await api.upload(api.admin, "a.txt", b"shared content")).status_code == 201
    assert (await api.upload(other, "a.txt", b"shared content")).status_code == 201


async def test_ask_screen_is_told_when_answers_leave_the_server(api, monkeypatch):
    from app.services.rag.rag_service import rag_service

    r = await api.client.get("/api/v1/rag/info", headers=api.admin)
    assert r.status_code == 200 and r.json() == {"external_host": None}

    monkeypatch.setattr(rag_service, "generator", api_generator(monkeypatch, "api.example-llm.com"))
    assert (await api.client.get("/api/v1/rag/info", headers=api.admin)).json() == {"external_host": "api.example-llm.com"}
    monkeypatch.setattr(settings, "LLM_ALLOWED_HOSTS", "")  # not allowlisted: nothing is sent
    assert (await api.client.get("/api/v1/rag/info", headers=api.admin)).json() == {"external_host": None}
