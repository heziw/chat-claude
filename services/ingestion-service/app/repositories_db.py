"""MSSQL access for the `repository_files` table (knowledge repositories --
see infra/docker/mssql-init.sql / CONTRACTS.md). Deliberately a parallel
module to app/db.py rather than a shared/polymorphic one, mirroring how
app/db.py itself is organized and the same "sibling table" rationale
CONTRACTS.md gives for repository_files vs file_metadata.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

import json

from app.db import get_conn

logger = logging.getLogger(__name__)


def get_pipeline_config(repository_id: str) -> dict[str, Any]:
    """Read knowledge_repositories.pipeline_config for a repository (JSON
    text column -- same parse-on-read convention the gateway uses). Used by
    POST /repositories/{id}/ingest (app/main.py) to decide which post_steps
    (see app/post_steps.py) to chain after ingestion. Returns {} if the
    repository doesn't exist or the column is unparseable -- never raises,
    since a bad/missing config should just mean "no post-steps", not a
    failed ingest.
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pipeline_config FROM knowledge_repositories WHERE id = %s", (repository_id,))
            row = cur.fetchone()
    if row is None:
        return {}
    try:
        return json.loads(row["pipeline_config"]) or {}
    except (TypeError, json.JSONDecodeError):
        logger.warning("Unparseable pipeline_config for repository_id=%s", repository_id)
        return {}


def create_repository_file(
    repository_id: str,
    original_name: str,
    file_type: str,
    nfs_path: str,
    size_bytes: int,
) -> str:
    """Insert a new repository_files row with index_status='pending'.
    Returns the generated file_id (UUID string).
    """
    file_id = str(uuid.uuid4())
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO repository_files
                    (id, repository_id, original_name, file_type, nfs_path, size_bytes, index_status)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                """,
                (file_id, repository_id, original_name, file_type, nfs_path, size_bytes),
            )
    return file_id


def update_index_status(
    file_id: str,
    index_status: str,
    milvus_partition: str | None = None,
    structured_store_ref: str | None = None,
    error_message: str | None = None,
) -> None:
    """Same COALESCE-based update shape as app/db.py's update_index_status."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE repository_files
                SET index_status = %s,
                    milvus_partition = COALESCE(%s, milvus_partition),
                    structured_store_ref = COALESCE(%s, structured_store_ref),
                    error_message = %s
                WHERE id = %s
                """,
                (index_status, milvus_partition, structured_store_ref, error_message, file_id),
            )


def update_summary(file_id: str, summary: str) -> None:
    """Post-ingest "summarize" step result (M7, app/post_steps.py)."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE repository_files SET summary = %s WHERE id = %s", (summary, file_id))


def update_translated_text(file_id: str, translated_text: str) -> None:
    """Post-ingest "translate" step result (M7, app/post_steps.py)."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE repository_files SET translated_text = %s WHERE id = %s", (translated_text, file_id)
            )


def get_repository_file(file_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM repository_files WHERE id = %s", (file_id,))
            row = cur.fetchone()
            return dict(row) if row else None


def list_repository_files(repository_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM repository_files WHERE repository_id = %s",
                (repository_id,),
            )
            return [dict(r) for r in cur.fetchall()]


def resolve_file(file_id: str) -> dict[str, Any] | None:
    """Two-table file-resolution convention from CONTRACTS.md's "Knowledge
    repositories" section: given a bare file_id, check file_metadata
    (conversation-owned) first, then repository_files. Returns the row with
    an added 'owner_kind' key ('conversation' | 'repository'), or None if the
    file_id exists in neither table.
    """
    from app import db as conversation_db

    row = conversation_db.get_file_metadata(file_id)
    if row is not None:
        return {**row, "owner_kind": "conversation"}

    row = get_repository_file(file_id)
    if row is not None:
        return {**row, "owner_kind": "repository"}

    return None
