"""Whole-document questions, calculation checks, busy-service retries and backwards Arabic from OCR."""
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services.rag import providers
from app.services.rag.arabic_ocr import looks_backwards, repair_backwards_arabic
from app.services.rag.providers import OpenAICompatibleGenerator
from app.services.rag.whole_document import broad_intent, checked_results, fit_budget, pages_from_chunks

pytestmark = pytest.mark.asyncio


async def test_question_types():
    assert broad_intent("Summarise the leave policy") == "broad"
    assert broad_intent("لخص سياسة الإجازات") == "broad"
    assert broad_intent("What is the total of all unit prices?") == "broad"
    assert broad_intent("How many employees work in Dubai?") == "count"
    assert broad_intent("Compare the 2025 and 2026 travel policy") == "compare"
    assert broad_intent("What is the hotel limit?") is None
    assert broad_intent("Who approves claims of AED 8,000?") is None


async def test_calculations_are_checked():
    assert checked_results("AED 750 + AED 200 = AED 950 [1]") == ({"950"}, True)
    assert checked_results("1,580 + 4,875 = 6,455") == ({"6455"}, True)
    assert checked_results("average (120 + 80) / 2 = 100") == ({"100"}, True)
    assert checked_results("100 + 200 = 400")[1] is False
    assert checked_results("No calculation here, page 2.") == (set(), True)


async def test_pages_are_rebuilt_without_the_overlap_or_repeated_header():
    chunk = lambda i, text: SimpleNamespace(id=str(i), document_id="d", page_number=1, chunk_text=text)
    pages = pages_from_chunks([
        chunk(1, "Item | Price A | 1 B | 2 C | 3"),
        chunk(2, "Item | Price B | 2 C | 3 D | 4 E | 5"),
    ])
    assert pages[0]["chunk_text"] == "Item | Price A | 1 B | 2 C | 3 D | 4 E | 5"


async def test_large_documents_keep_the_most_related_pages_in_reading_order():
    pages = [{"document_id": "d", "page_number": n, "chunk_text": "w " * 100, "word_count": 100} for n in range(1, 6)]
    kept, used, total = fit_budget(pages, {("d", 4): 0.9, ("d", 2): 0.5}, budget_words=250)
    assert [p["page_number"] for p in kept] == [2, 4] and (used, total) == (2, 5)
    assert fit_budget(pages, {}, budget_words=1000)[1:] == (5, 5)


def generator(monkeypatch, replies, calls):
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.example-llm.com/openai/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "big-model")
    monkeypatch.setattr(settings, "LLM_FALLBACK_MODEL", "small-model")
    monkeypatch.setattr(settings, "LLM_ALLOWED_HOSTS", "api.example-llm.com")
    monkeypatch.setattr(settings, "LLM_API_KEY", "k")

    class Response:
        def __init__(self, status, content=""):
            self.status_code, self._content, self.headers = status, content, {"retry-after": "0"}

        def json(self):
            return {"choices": [{"message": {"content": self._content}}]}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append(json["model"])
            return Response(*replies.pop(0))

    monkeypatch.setattr(providers.httpx, "AsyncClient", Client)
    return OpenAICompatibleGenerator()


PAGE = [{"chunk_text": "Price list: valve 750, gauge 200", "source_label": "prices.xlsx, page 1"}]


async def test_busy_service_is_retried_then_the_second_model_answers(monkeypatch):
    calls = []
    gen = generator(monkeypatch, [(429,), (429,), (200, "Total: 750 + 200 = 950 [1]")], calls)
    result = await gen.generate_async("total of all prices?", PAGE, intent="broad")
    assert calls == ["big-model", "big-model", "small-model"]
    assert result["answer"] == "Total: 750 + 200 = 950 [1]" and result["generator"] == "api/small-model"


async def test_a_wrong_total_is_not_shown(monkeypatch):
    gen = generator(monkeypatch, [(200, "Total: 750 + 200 = 1050 [1]")], [])
    result = await gen.generate_async("total of all prices?", PAGE, intent="broad")
    assert "1050" not in result["answer"] and result["generator"] == "extractive"


async def test_a_count_may_use_a_number_not_in_the_document(monkeypatch):
    gen = generator(monkeypatch, [(200, "There are 2 items: valve and gauge [1].")], [])
    result = await gen.generate_async("how many items?", PAGE, intent="count")
    assert result["generator"] == "api/big-model"


async def test_backwards_arabic_from_ocr_is_put_right():
    words = "Identity Number / :ةيوهلا مقر 784-1988-3138412-2 يسماشل! فيس دشار ملاس :مسالا".split()
    lines = [1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2]
    assert " ".join(repair_backwards_arabic(words, lines)) == (
        "Identity Number / رقم الهوية: 784-1988-3138412-2 الاسم: سالم راشد سيف الشامسي"
    )


async def test_correct_arabic_is_left_alone():
    words = "شركة كويلون للاختبار - إشعار داخلي بدل السكن الشهري للموظفين هو 4500 درهم".split()
    assert not looks_backwards(words)
    assert repair_backwards_arabic(words, [1] * len(words)) == words


async def test_quantity_questions_are_lookups_not_counts():
    assert broad_intent("How many days do I have to submit an expense claim?") is None
    assert broad_intent("كم يومًا مدة إجازة الأمومة؟") is None
    assert broad_intent("كم عدد الموظفين في دبي؟") == "count"


async def test_differences_are_checked():
    assert checked_results("750 − 650 = 100 and 500 − 450 = 50") == ({"100", "50"}, True)
    assert checked_results("500 − 450 = 100")[1] is False


async def test_spreadsheet_columns_are_totalled_exactly():
    from app.services.rag.whole_document import table_summaries

    pages = [
        "=== Sheet: Prices ===\n\nCode | Item | Price (AED)\nA1 | Valve | 1,200\nA2 | Gauge | 4,875",
        "=== Sheet: Prices ===\nCode | Item | Price (AED)\nA3 | Pipe | 25.5",
    ]
    (summary,) = table_summaries(pages)
    assert "Prices (3 rows)" in summary
    assert "Price (AED): 3 rows, total 6,100.5, average 2,033.5, highest 4,875 (A2 Gauge), lowest 25.5 (A3 Pipe)." in summary
    assert table_summaries(["just text, no table"]) == []


async def test_a_busy_service_says_so(monkeypatch):
    gen = generator(monkeypatch, [(429,), (429,), (429,), (429,)], [])
    result = await gen.generate_async("total?", PAGE, intent="broad")
    assert result["answer"].startswith("The AI service is busy right now") and result["ai_offline"] is True


async def test_plural_question_words_match_singular_document_words():
    from app.services.rag.arabic_normalizer import singular

    assert [singular(w) for w in ["employees", "offices", "policies", "boxes"]] == ["employee", "office", "policy", "box"]
    assert [singular(w) for w in ["business", "status", "analysis", "الموظفين"]] == ["business", "status", "analysis", "الموظفين"]


async def test_list_numbering_and_citations_are_not_treated_as_facts(monkeypatch):
    from app.services.rag.providers import stated_numbers

    answer = "Rules:\n1. Store records.\n7. Do not delete records. [3]\n8. Review yearly, fee AED 900."
    assert stated_numbers(answer) == {"900"}
    reply = "القواعد:\n1. تخزين السجلات.\n2. التسمية.\n3. المالك.\n[1]"
    gen = generator(monkeypatch, [(200, reply)], [])
    result = await gen.generate_async("ما هي القواعد؟", PAGE)
    assert result["generator"] == "api/big-model"
