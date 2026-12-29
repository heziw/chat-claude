"""Translation post-ingest step (M7): translate a document's full text,
writing the result to repository_files.translated_text (see
app/post_steps.py). MOCK_LLM pattern mirrors app/vision.py's caption_image
exactly: best-effort, never fails ingestion over an enrichment step.
"""
from __future__ import annotations

import logging

import requests

from app.config import settings

logger = logging.getLogger(__name__)

DEFAULT_TARGET_LANGUAGE = "English"


def translate_text(text: str, target_language: str = DEFAULT_TARGET_LANGUAGE) -> str:
    """Return a translation of `text` into `target_language`, or "" on any
    failure or empty input.
    """
    if not text.strip():
        return ""

    if settings.MOCK_LLM:
        return f"[תרגום מדומה ל{target_language}, {len(text)} תווים]"

    url = f"{settings.VLLM_GENERATION_URL.rstrip('/')}/chat/completions"
    prompt = (
        f"Translate the following document to {target_language}. "
        f"Return only the translation, no commentary.\n\n{text}"
    )
    payload = {
        "model": settings.VLLM_GENERATION_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    try:
        resp = requests.post(url, json=payload, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()
    except Exception as exc:
        logger.warning("translate_text: call to %s failed: %s", url, exc)
        return ""
