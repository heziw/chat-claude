"""MSSQL access for retrieval-orchestrator's query-routing logic.

Read-only access to `file_metadata` (see shared/CONTRACTS.md). Modeled on
ingestion-service's app/db.py: a short-lived python-tds (pytds) connection
per call -- simple and safe to use from the FastAPI request-handling
process, no connection pool to manage.

Used by app/main.py to figure out, per conversation, which files exist and
of what type/status, so `classify_query()` can route between the
factual / structured / summarize / multi paths.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any

import pytds

from app.config import settings

logger = logging.getLogger(__name__)


@contextmanager
def get_conn():
    conn = pytds.connect(
        server=settings.MSSQL_HOST,
        port=settings.MSSQL_PORT,
        database=settings.MSSQL_DATABASE,
        user=settings.MSSQL_USER,
        password=settings.MSSQL_PASSWORD,
        as_dict=True,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_files_for_conversation(conversation_id: str) -> list[dict[str, Any]]:
    """All file_metadata rows for this conversation, newest-first by
    created_at. The newest-first ordering lets callers pick "the most
    recently uploaded file" with a simple `[0]` (used by the summarize
    route when a conversation has more than one non-structured file).
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, original_name, file_type, index_status,
                       structured_store_ref, milvus_partition, created_at
                FROM file_metadata
                WHERE conversation_id = %s
                ORDER BY created_at DESC
                """,
                (conversation_id,),
            )
            return [dict(r) for r in cur.fetchall()]


def get_parent_texts(chunk_ids: list[str]) -> dict[str, str]:
    """Parent-document / "small-to-big" retrieval (CONTRACTS.md "Knowledge
    repositories" / M6b): returns {chunk_id: parent_text} for whichever of
    `chunk_ids` have a chunk_parent_text row (written by ingestion-service
    only for chunks whose page/section was actually bigger than the chunk
    itself -- see ingestion-service's _build_parent_text_rows). Chunk ids
    with no row are simply absent from the returned dict; callers fall back
    to the chunk's own text for those.
    """
    if not chunk_ids:
        return {}
    with get_conn() as conn:
        with conn.cursor() as cur:
            placeholders = ", ".join(["%s"] * len(chunk_ids))
            cur.execute(
                f"SELECT chunk_id, parent_text FROM chunk_parent_text WHERE chunk_id IN ({placeholders})",
                tuple(chunk_ids),
            )
            return {r["chunk_id"]: r["parent_text"] for r in cur.fetchall()}


def list_ready_files_for_repositories(repository_ids: list[str]) -> list[dict[str, Any]]:
    """repository_files rows (index_status='ready' only -- unlike
    list_files_for_conversation, which lets the caller filter status itself)
    across all of `repository_ids`, newest-first. Same column shape as
    list_files_for_conversation (plus `repository_id`, absent on
    conversation-owned rows) so _get_file_counts can union the two lists
    without any field-mapping, and so callers can tell which repository (if
    any) a file came from -- used by M8's citation enrichment to pick the
    right download endpoint (see CONTRACTS.md "Knowledge repositories").
    """
    if not repository_ids:
        return []
    with get_conn() as conn:
        with conn.cursor() as cur:
            placeholders = ", ".join(["%s"] * len(repository_ids))
            cur.execute(
                f"""
                SELECT id, repository_id, original_name, file_type, index_status,
                       structured_store_ref, milvus_partition, created_at
                FROM repository_files
                WHERE repository_id IN ({placeholders}) AND index_status = 'ready'
                ORDER BY created_at DESC
                """,
                tuple(repository_ids),
            )
            return [dict(r) for r in cur.fetchall()]
