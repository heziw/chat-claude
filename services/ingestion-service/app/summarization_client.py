"""Client for summarization-service (:8003). See shared/CONTRACTS.md.

Used by app/post_steps.py's "summarize" post-ingest step. Simpler than
retrieval-orchestrator's summarization_client.py (no SSE progress events to
forward here -- this runs inside a Celery task, not a live request), but the
same POST /summarize + poll GET /summarize/{task_id} shape and timeouts.
Uses `requests` (not httpx) to match this service's existing HTTP client
choice (see app/vision.py) -- httpx isn't a dependency here.
"""
from __future__ import annotations

import logging
import time

import requests

from app.config import settings

logger = logging.getLogger(__name__)


class SummarizationError(Exception):
    """Raised when summarization-service is unreachable or returns an
    error status."""


def summarize_and_wait(file_id: str) -> str:
    """POST /summarize, poll until ready/failed/timeout, return the summary
    text. Raises SummarizationError on failure/timeout -- callers (see
    app/post_steps.py) treat that as a best-effort step failing, not a
    reason to fail the whole ingestion.
    """
    url = f"{settings.SUMMARIZATION_SERVICE_URL.rstrip('/')}/summarize"
    try:
        resp = requests.post(url, json={"file_id": file_id}, timeout=settings.HTTP_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise SummarizationError(f"summarization-service unreachable at {url}: {exc}") from exc

    if resp.status_code >= 400:
        raise SummarizationError(
            f"summarization-service returned {resp.status_code} for file_id={file_id}: {resp.text}"
        )
    task_id = resp.json()["task_id"]

    status_url = f"{settings.SUMMARIZATION_SERVICE_URL.rstrip('/')}/summarize/{task_id}"
    deadline = time.monotonic() + settings.SUMMARIZE_POLL_TIMEOUT_SECONDS
    while True:
        try:
            poll_resp = requests.get(status_url, timeout=settings.HTTP_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            raise SummarizationError(f"summarization-service unreachable at {status_url}: {exc}") from exc

        if poll_resp.status_code >= 400:
            raise SummarizationError(
                f"summarization-service returned {poll_resp.status_code} for task_id={task_id}: {poll_resp.text}"
            )
        result = poll_resp.json()
        status = result.get("status")
        if status == "ready":
            return result.get("summary") or ""
        if status == "failed":
            raise SummarizationError(f"summarize task {task_id} failed: {result.get('error')}")
        if time.monotonic() >= deadline:
            raise SummarizationError(f"summarize task {task_id} timed out")
        time.sleep(settings.SUMMARIZE_POLL_INTERVAL_SECONDS)
