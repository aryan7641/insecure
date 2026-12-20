from __future__ import annotations

from insurance_extractor.llm import CompactLLMExtractor, LLMExtractionError


def test_explicit_gemini_model_wins_when_both_provider_keys_exist(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    extractor = CompactLLMExtractor(model="gemini-3.5-flash-lite")

    assert extractor._provider == "gemini"


def test_explicit_openai_model_wins_when_both_provider_keys_exist(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    extractor = CompactLLMExtractor(model="gpt-4.1-mini")

    assert extractor._provider == "openai"


def test_groq_is_used_when_gemini_fails(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    extractor = CompactLLMExtractor(model="gemini-3.5-flash-lite")
    expected = object()

    def fail_gemini(*args, **kwargs):
        raise LLMExtractionError("Gemini unavailable")

    monkeypatch.setattr(extractor, "_extract_gemini", fail_gemini)
    monkeypatch.setattr(extractor, "_extract_groq", lambda *args, **kwargs: expected)

    assert extractor.extract("motor", "policy text", []) is expected
    assert extractor.last_provider == "groq"
