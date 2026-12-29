"""Contextual retrieval (Anthropic's technique; see CONTRACTS.md "Knowledge
repositories" / M6a): prepend a short LLM-generated context sentence to a
chunk before embedding it, so the embedding vector captures surrounding
context (e.g. "this is from the Reimbursement section of the Expense
Policy") that the bare chunk text alone wouldn't. The enriched text is used
ONLY for the embedding call -- the chunk's stored `text` (citations, prompt
context) stays the original, unenriched text, so this is purely an
embedding-quality improvement, invisible to the end user.

MOCK_LLM pattern mirrors app/vision.py's caption_image exactly: best-effort,
never fails ingestion over an enrichment step.
"""
from __future__ import annotations

import logging

import requests

from app.config import settings

logger = logging.getLogger(__name__)

_CONTEXT_INSTRUCTION = (
    "להלן קטע מתוך מסמך. כתוב משפט קצר אחד (עד 20 מילים) שממקם את הקטע "
    "בתוך המסמך (לדוגמה: איזה נושא/סעיף/עמוד), כדי לשפר חיפוש סמנטי. "
    "אל תסכם את תוכן הקטע עצמו, רק את ההקשר שלו."
)


def contextualize_chunk(chunk_text: str, document_title: str, parent_text: str | None = None) -> str:
    """Return `chunk_text` prepended with a short contextualizing sentence
    for embedding purposes, or `chunk_text` unchanged if context generation
    fails or returns nothing -- best-effort, same policy as
    vision.py:caption_image.
    """
    context = _generate_context(chunk_text, document_title, parent_text)
    return f"{context}\n\n{chunk_text}" if context else chunk_text


def _generate_context(chunk_text: str, document_title: str, parent_text: str | None) -> str:
    if settings.MOCK_LLM:
        return f'[הקשר מדומה: קטע מתוך "{document_title}"]'

    url = f"{settings.VLLM_GENERATION_URL.rstrip('/')}/chat/completions"
    surrounding = parent_text or chunk_text
    prompt = (
        f"{_CONTEXT_INSTRUCTION}\n\n"
        f"שם המסמך: {document_title}\n"
        f"הקשר מורחב (העמוד/הסעיף המלא):\n{surrounding[:2000]}\n\n"
        f"הקטע הספציפי:\n{chunk_text}"
    )
    payload = {
        "model": settings.VLLM_GENERATION_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    try:
        resp = requests.post(url, json=payload, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()
    except Exception as exc:
        logger.warning("contextualize_chunk: call to %s failed: %s", url, exc)
        return ""
