"""Ingestion Agent — downloads, parses, and stores documents."""

import difflib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
TEXT_STORE_DIR = DATA_DIR / "text_store"

_HEADERS = {"User-Agent": "DocumentMonitorBot/0.1"}


def _extract_text_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    return soup.get_text(separator="\n", strip=True)


def _extract_text_from_pdf(pdf_bytes: bytes) -> str:
    try:
        import io
        import pdfplumber

        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception:
        logger.exception("PDF extraction failed")
        return ""


def _url_to_key(url: str) -> str:
    import hashlib
    return hashlib.sha256(url.encode()).hexdigest()


def _load_previous_text(url: str) -> str | None:
    TEXT_STORE_DIR.mkdir(parents=True, exist_ok=True)
    path = TEXT_STORE_DIR / (_url_to_key(url) + ".txt")
    return path.read_text() if path.exists() else None


def _save_text(url: str, text: str) -> None:
    TEXT_STORE_DIR.mkdir(parents=True, exist_ok=True)
    path = TEXT_STORE_DIR / (_url_to_key(url) + ".txt")
    path.write_text(text)


def compute_diff(old_text: str, new_text: str, *, context_lines: int = 3) -> str:
    """Return a unified diff between old and new document text."""
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff = difflib.unified_diff(old_lines, new_lines, fromfile="previous", tofile="current", n=context_lines)
    return "".join(diff)


def download_document(url: str, *, timeout: int = 30, max_retries: int = 3) -> tuple[bytes, str]:
    """Download a document with exponential backoff retry."""
    delay = 2
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = requests.get(url, timeout=timeout, headers=_HEADERS)
            if resp.status_code < 500:
                resp.raise_for_status()
                return resp.content, resp.headers.get("Content-Type", "")
            raise requests.HTTPError(f"Server error {resp.status_code}", response=resp)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_retries:
                logger.warning("Download failed (attempt %d/%d), retrying in %ds: %s", attempt + 1, max_retries, delay, exc)
                time.sleep(delay)
                delay *= 2
    raise last_exc  # type: ignore[misc]


def parse_document(content: bytes, content_type: str) -> str:
    """Extract plain text from raw document bytes."""
    if "pdf" in content_type:
        return _extract_text_from_pdf(content)
    if "html" in content_type or "xml" in content_type:
        return _extract_text_from_html(content.decode("utf-8", errors="replace"))
    return content.decode("utf-8", errors="replace")


def ingest(crawl_manifest: list[dict]) -> list[dict]:
    """Process a list of crawled document metadata, download and parse each."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    processed: list[dict] = []

    for doc in crawl_manifest:
        url = doc.get("url", "")
        if not url:
            continue

        logger.info("Ingesting %s", url)
        try:
            content, content_type = download_document(url)
            text = parse_document(content, content_type)
        except Exception:
            logger.exception("Failed to ingest %s", url)
            continue

        record = {
            "source_name": doc.get("source_name", ""),
            "url": url,
            "title": doc.get("title", "Untitled"),
            "doc_type": doc.get("doc_type", "unknown"),
            "published_date": doc.get("published_date"),
            "ingested_at": datetime.now(timezone.utc).isoformat(),
            "text": text,
            "text_length": len(text),
            "is_update": bool(doc.get("updated")),
        }

        # Compute diff for updated documents
        if doc.get("updated"):
            prev_text = _load_previous_text(url)
            if prev_text is not None:
                diff = compute_diff(prev_text, text)
                record["change_diff"] = diff
                record["diff_lines"] = diff.count("\n")
                logger.info("Change diff computed: %d lines for %s", record["diff_lines"], url)
            else:
                logger.debug("No previous text stored for %s; diff skipped", url)

        _save_text(url, text)
        processed.append(record)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = PROCESSED_DIR / f"ingested_{timestamp}.json"
    out_path.write_text(json.dumps(processed, indent=2))
    logger.info("Ingestion complete: %d documents processed", len(processed))
    return processed


def ingest_from_latest_crawl() -> list[dict]:
    """Find the most recent crawl manifest and ingest its documents."""
    manifests = sorted(RAW_DIR.glob("crawl_*.json"), reverse=True)
    if not manifests:
        logger.warning("No crawl manifests found")
        return []
    with open(manifests[0]) as f:
        crawl_data = json.load(f)
    return ingest(crawl_data)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    results = ingest_from_latest_crawl()
    print(f"Ingested {len(results)} documents.")
