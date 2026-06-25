"""Tests for the three pipeline superpowers: retry, diffing, and status."""

import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest
import requests

from agents.crawler import _get_with_retry, pipeline_status
from agents.ingestion import compute_diff, _load_previous_text, _save_text


# ---------------------------------------------------------------------------
# Superpower 1: HTTP retry with exponential backoff
# ---------------------------------------------------------------------------

def test_retry_succeeds_after_transient_5xx():
    responses = [
        MagicMock(status_code=503),
        MagicMock(status_code=200, headers={}),
    ]
    responses[0].raise_for_status.side_effect = requests.HTTPError("503")
    responses[1].raise_for_status.return_value = None

    with patch("agents.crawler.requests.get", side_effect=responses) as mock_get, \
         patch("agents.crawler.time.sleep"):
        resp = _get_with_retry("https://example.com", max_retries=2)

    assert mock_get.call_count == 2
    assert resp.status_code == 200


def test_retry_raises_after_exhausting_attempts():
    with patch("agents.crawler.requests.get", side_effect=requests.ConnectionError("timeout")), \
         patch("agents.crawler.time.sleep"):
        with pytest.raises(requests.ConnectionError):
            _get_with_retry("https://example.com", max_retries=2)


def test_retry_does_not_retry_4xx():
    mock_resp = MagicMock(status_code=404)
    mock_resp.raise_for_status.side_effect = requests.HTTPError("404")

    with patch("agents.crawler.requests.get", return_value=mock_resp) as mock_get:
        with pytest.raises(requests.HTTPError):
            _get_with_retry("https://example.com", max_retries=3)

    assert mock_get.call_count == 1


# ---------------------------------------------------------------------------
# Superpower 2: Document change diffing
# ---------------------------------------------------------------------------

def test_compute_diff_detects_added_lines():
    old = "Line one\nLine two\n"
    new = "Line one\nLine two\nLine three\n"
    diff = compute_diff(old, new)
    assert "+Line three" in diff


def test_compute_diff_detects_removed_lines():
    old = "Line one\nLine two\n"
    new = "Line one\n"
    diff = compute_diff(old, new)
    assert "-Line two" in diff


def test_compute_diff_identical_text_is_empty():
    text = "No changes here.\n"
    assert compute_diff(text, text) == ""


def test_save_and_load_previous_text(tmp_path):
    with patch("agents.ingestion.TEXT_STORE_DIR", tmp_path):
        _save_text("https://example.com/doc", "hello world")
        result = _load_previous_text("https://example.com/doc")
    assert result == "hello world"


def test_load_previous_text_returns_none_when_absent(tmp_path):
    with patch("agents.ingestion.TEXT_STORE_DIR", tmp_path):
        result = _load_previous_text("https://example.com/never-seen")
    assert result is None


# ---------------------------------------------------------------------------
# Superpower 3: pipeline_status summary
# ---------------------------------------------------------------------------

def test_pipeline_status_no_db(tmp_path):
    with patch("agents.crawler.DB_PATH", tmp_path / "nonexistent.db"), \
         patch("agents.crawler.RAW_DIR", tmp_path / "raw"):
        status = pipeline_status()

    assert status["total_seen"] == 0
    assert status["last_crawl"] is None
    assert status["manifests"] == 0


def test_pipeline_status_with_data(tmp_path):
    db_path = tmp_path / "crawler_state.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE seen_documents (url TEXT PRIMARY KEY, content_hash TEXT, first_seen TEXT, last_checked TEXT)"
    )
    conn.execute(
        "INSERT INTO seen_documents VALUES (?, ?, ?, ?)",
        ("https://example.com/a", "abc", "2026-06-01T00:00:00+00:00", "2026-06-25T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()

    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / "crawl_20260625_080000.json").write_text("[]")
    (raw_dir / "crawl_20260624_080000.json").write_text("[]")

    with patch("agents.crawler.DB_PATH", db_path), \
         patch("agents.crawler.RAW_DIR", raw_dir):
        status = pipeline_status()

    assert status["total_seen"] == 1
    assert status["last_crawl"] == "2026-06-25T00:00:00+00:00"
    assert status["manifests"] == 2
