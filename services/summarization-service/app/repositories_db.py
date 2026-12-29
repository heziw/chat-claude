"""MSSQL access for the `repository_files` table (knowledge repositories --
see CONTRACTS.md). Parallel module to app/db.py, same rationale as
ingestion-service's app/repositories_db.py.
"""
from __future__ import annotations

import logging
from typing import Any

from app.db import get_conn

logger = logging.getLogger(__name__)


def get_repository_file(file_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM repository_files WHERE id = %s", (file_id,))
            row = cur.fetchone()
            return dict(row) if row else None


def resolve_file(file_id: str) -> dict[str, Any] | None:
    """Two-table file-resolution convention (CONTRACTS.md "Knowledge
    repositories"): check file_metadata (conversation-owned) first, then
    repository_files. Returns the row with an added 'owner_kind' key
    ('conversation' | 'repository'), or None if the file_id is in neither.
    """
    from app import db as conversation_db

    row = conversation_db.get_file_metadata(file_id)
    if row is not None:
        return {**row, "owner_kind": "conversation"}

    row = get_repository_file(file_id)
    if row is not None:
        return {**row, "owner_kind": "repository"}

    return None
