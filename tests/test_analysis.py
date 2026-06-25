"""Tests for the Analysis Agent."""

import json
from unittest.mock import MagicMock, patch

from agents.analysis import analyze_document


def _make_doc(**kwargs):
    return {
        "title": "Test Regulation",
        "source_name": "Federal Register",
        "published_date": "2026-06-01",
        "url": "https://example.com/doc1",
        "doc_type": "regulation",
        "text": "This regulation establishes new emissions standards.",
        **kwargs,
    }


def _mock_client(response_json: dict) -> MagicMock:
    content_block = MagicMock()
    content_block.text = json.dumps(response_json)
    message = MagicMock()
    message.content = [content_block]
    client = MagicMock()
    client.messages.create.return_value = message
    return client


def test_analyze_document_returns_required_keys():
    response = {
        "summary": "A new emissions rule.",
        "entities": ["EPA"],
        "key_changes": "Tighter limits on PM2.5.",
        "topics": ["environment", "regulation"],
        "significance": "high — broad industry impact",
    }
    client = _mock_client(response)
    result = analyze_document(_make_doc(), client=client)
    assert result["url"] == "https://example.com/doc1"
    assert result["title"] == "Test Regulation"
    assert result["analysis"]["summary"] == "A new emissions rule."
    assert result["analysis"]["significance"] == "high — broad industry impact"


def test_analyze_document_handles_invalid_json():
    content_block = MagicMock()
    content_block.text = "not valid json at all"
    message = MagicMock()
    message.content = [content_block]
    client = MagicMock()
    client.messages.create.return_value = message

    result = analyze_document(_make_doc(), client=client)
    assert "raw_response" in result["analysis"]
    assert result["analysis"]["raw_response"] == "not valid json at all"


def test_analyze_document_truncates_long_text():
    long_text = "x" * 100_000
    client = _mock_client({"summary": "ok", "entities": [], "topics": [], "significance": "low"})
    analyze_document(_make_doc(text=long_text), client=client)

    call_kwargs = client.messages.create.call_args
    prompt_sent = call_kwargs[1]["messages"][0]["content"]
    assert "x" * 80_001 not in prompt_sent


def test_analyze_document_passes_correct_model():
    client = _mock_client({"summary": "ok"})
    analyze_document(_make_doc(), client=client)
    called_model = client.messages.create.call_args[1]["model"]
    assert called_model == "claude-sonnet-4-6"
