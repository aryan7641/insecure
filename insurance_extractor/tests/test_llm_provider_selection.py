from __future__ import annotations

from insurance_extractor.llm import CompactLLMExtractor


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
