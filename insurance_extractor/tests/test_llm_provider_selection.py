from __future__ import annotations

from insurance_extractor.llm import CompactLLMExtractor, LLMExtractionError


def test_explicit_primary_provider_selects_gemini(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("EXTRACTION_PRIMARY_PROVIDER", "gemini")

    extractor = CompactLLMExtractor(model="gemini-3.5-flash-lite")

    assert extractor._provider == "gemini"


def test_explicit_primary_provider_selects_openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("EXTRACTION_PRIMARY_PROVIDER", "openai")

    extractor = CompactLLMExtractor(model="gpt-4.1-mini")

    assert extractor._provider == "openai"


def test_gemini_is_used_when_groq_fails(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.delenv("EXTRACTION_PRIMARY_PROVIDER", raising=False)
    extractor = CompactLLMExtractor()
    assert extractor._provider == "groq"
    expected = object()

    def fail_groq(*args, **kwargs):
        raise LLMExtractionError("Groq unavailable")

    monkeypatch.setattr(extractor, "_extract_groq", fail_groq)
    monkeypatch.setattr(extractor, "_extract_gemini", lambda *args, **kwargs: expected)

    assert extractor.extract("motor", "policy text", []) is expected
    assert extractor.last_provider == "gemini"
