"""MSSQL access for chunk_parent_text (parent-document / "small-to-big"
retrieval -- see CONTRACTS.md "Knowledge repositories" / M6b). Shared by
both the conversation- and repository-owned embedding pipelines
(app/tasks.py), so it's a standalone module rather than living in app/db.py
or app/repositories_db.py.
"""
from __future__ import annotations

import logging
from typing import Any

from app.db import get_conn

logger = logging.getLogger(__name__)


def write_parent_texts(rows: list[dict[str, Any]]) -> None:
    """Insert one row per chunk whose parent_text is worth storing
    separately (see app/tasks.py's call sites -- they only pass rows where
    parent_text differs from the chunk's own text; nothing to gain storing
    an identical copy). Each row: {"chunk_id", "parent_text", "owner_kind",
    "owner_id"}.

    Best-effort: logs and swallows failures rather than failing the whole
    ingestion task -- same "enrichment never fails ingestion" policy as
    app/vision.py's caption failures.
    """
    if not rows:
        return
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                for row in rows:
                    cur.execute(
                        """
                        INSERT INTO chunk_parent_text (chunk_id, parent_text, owner_kind, owner_id)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (row["chunk_id"], row["parent_text"], row["owner_kind"], row["owner_id"]),
                    )
    except Exception as exc:
        logger.warning("Failed to write %d chunk_parent_text row(s) (%s); continuing without them", len(rows), exc)
