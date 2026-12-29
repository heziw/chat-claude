"""Celery app + ingestion tasks.

Broker and result backend are both REDIS_URL per CONTRACTS.md. We also use
a plain Redis key (separate from Celery's own result keys) to remember the
task_id -> file_id mapping, so GET /ingest/{task_id}/status can look up the
file_metadata row for a given task_id.

Two pipelines, selected by file_type (see CONTRACTS.md):
  - pdf | docx | image  -> parse_file() -> chunk -> embed -> Milvus
  - xlsx | csv | json   -> parse_structured() -> DataFrame -> parquet
                            side-store (no embedding, no Milvus at all)
"""
from __future__ import annotations

import logging
from pathlib import Path

import redis
from celery import Celery

from app import db, milvus_client, parent_text_db, post_steps, repositories_db
from app.config import settings
from app.context_enrichment import contextualize_chunk
from app.embeddings import embed_texts
from app.parsing import Chunk, parse_file, parse_structured

logger = logging.getLogger(__name__)

STRUCTURED_FILE_TYPES = {"xlsx", "csv", "json"}

celery_app = Celery(
    "ingestion_service",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    # Every service on this REDIS_URL shares one Redis instance/db (see
    # CONTRACTS.md). Celery's default queue name ("celery") is the same for
    # every app unless overridden, so two services' workers would otherwise
    # steal each other's tasks when both run concurrently against the same
    # broker (observed in practice against summarization-service). Give each
    # service its own default queue.
    task_default_queue="ingestion",
)

_redis_client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
_TASK_FILE_KEY_PREFIX = "ingest:task_to_file:"
_TASK_FILE_TTL_SECONDS = 7 * 24 * 3600  # 1 week, plenty for a status check window


def remember_task_file(task_id: str, file_id: str) -> None:
    _redis_client.set(f"{_TASK_FILE_KEY_PREFIX}{task_id}", file_id, ex=_TASK_FILE_TTL_SECONDS)


def lookup_file_id_for_task(task_id: str) -> str | None:
    return _redis_client.get(f"{_TASK_FILE_KEY_PREFIX}{task_id}")


def _build_parent_text_rows(
    chunks: list[Chunk], chunk_ids: list[str], owner_kind: str, owner_id: str
) -> list[dict]:
    """Rows for parent_text_db.write_parent_texts: one per chunk whose
    parent_text (the whole page/section it was cut from -- see
    app/parsing.py's Chunk) is actually bigger than the chunk's own text.
    Skips chunks with no parent_text (captions/OCR output) and chunks where
    the page/section was small enough that parent_text == text (storing an
    identical copy would be pure overhead for M6b's parent-document
    retrieval -- nothing to expand to).
    """
    return [
        {"chunk_id": cid, "parent_text": c.parent_text, "owner_kind": owner_kind, "owner_id": owner_id}
        for c, cid in zip(chunks, chunk_ids)
        if c.parent_text and c.parent_text != c.text
    ]


def _sanitize_for_filename(name: str) -> str:
    """Make a sheet name safe to embed in a filename (no slashes, spaces
    collapsed, etc). Best-effort - this is purely for on-disk naming, the
    original sheet name is preserved in the metadata json.
    """
    safe = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in str(name))
    return safe or "sheet"


def _write_structured_side_store(
    conversation_id: str, file_id: str, sheets: dict
) -> str:
    """Write one or more pandas DataFrames (keyed by sheet name) to parquet
    under NFS_ROOT_PATH/<conversation_id>/structured/, and return the path
    to record in file_metadata.structured_store_ref.

    - Single sheet (csv/json always, xlsx with one sheet): one parquet file
      named "<file_id>.parquet"; structured_store_ref points directly at it.
    - Multiple sheets (xlsx with several sheets): one parquet file per
      sheet, named "<file_id>__<sanitized_sheet_name>.parquet", plus a
      small "<file_id>.meta.json" listing every sheet's original name and
      its parquet path; structured_store_ref points at the meta.json so
      downstream readers (structured-data-agent) know where to look for
      each sheet.
    """
    structured_dir = Path(settings.NFS_ROOT_PATH) / conversation_id / "structured"
    structured_dir.mkdir(parents=True, exist_ok=True)

    sheet_names = list(sheets.keys())

    if len(sheet_names) == 1:
        only_name = sheet_names[0]
        out_path = structured_dir / f"{file_id}.parquet"
        sheets[only_name].to_parquet(out_path, index=False)
        return str(out_path)

    files_by_sheet = {}
    for sheet_name, df in sheets.items():
        safe_name = _sanitize_for_filename(sheet_name)
        out_path = structured_dir / f"{file_id}__{safe_name}.parquet"
        df.to_parquet(out_path, index=False)
        files_by_sheet[sheet_name] = str(out_path)

    meta_path = structured_dir / f"{file_id}.meta.json"
    import json

    meta_path.write_text(
        json.dumps({"file_id": file_id, "sheets": sheet_names, "files": files_by_sheet}, ensure_ascii=False),
        encoding="utf-8",
    )
    return str(meta_path)


def _write_repository_structured_side_store(
    repository_id: str, file_id: str, sheets: dict
) -> str:
    """Repository-owned counterpart of _write_structured_side_store: same
    single-sheet-vs-multi-sheet shape, but under
    NFS_ROOT_PATH/repositories/<repository_id>/structured/ instead of
    NFS_ROOT_PATH/<conversation_id>/structured/.
    """
    structured_dir = Path(settings.NFS_ROOT_PATH) / "repositories" / repository_id / "structured"
    structured_dir.mkdir(parents=True, exist_ok=True)

    sheet_names = list(sheets.keys())

    if len(sheet_names) == 1:
        only_name = sheet_names[0]
        out_path = structured_dir / f"{file_id}.parquet"
        sheets[only_name].to_parquet(out_path, index=False)
        return str(out_path)

    files_by_sheet = {}
    for sheet_name, df in sheets.items():
        safe_name = _sanitize_for_filename(sheet_name)
        out_path = structured_dir / f"{file_id}__{safe_name}.parquet"
        df.to_parquet(out_path, index=False)
        files_by_sheet[sheet_name] = str(out_path)

    meta_path = structured_dir / f"{file_id}.meta.json"
    import json

    meta_path.write_text(
        json.dumps({"file_id": file_id, "sheets": sheet_names, "files": files_by_sheet}, ensure_ascii=False),
        encoding="utf-8",
    )
    return str(meta_path)


@celery_app.task(name="ingestion.process_repository_file", bind=True)
def process_repository_file_task(self, file_id: str, nfs_path: str, repository_id: str, file_type: str):
    """Repository-owned counterpart of process_file_task. Same file_type
    dispatch and the same parse_file/parse_structured/embed_texts reuse, but
    persists through repositories_db (not db) and, for the embedding
    pipeline, writes into the repository's repo_<id> Milvus partition with
    conversation_id="" (see CONTRACTS.md's "Knowledge repositories"
    section).
    """
    file_type_norm = (file_type or "").lower().lstrip(".")

    if file_type_norm in STRUCTURED_FILE_TYPES:
        return _process_repository_structured_file(self, file_id, nfs_path, repository_id, file_type_norm)
    return _process_repository_embedding_file(self, file_id, nfs_path, repository_id, file_type_norm)


def _process_repository_embedding_file(self, file_id: str, nfs_path: str, repository_id: str, file_type: str):
    """Repository-owned counterpart of _process_embedding_file."""
    try:
        repositories_db.update_index_status(file_id, "parsing")
        chunks = parse_file(file_type, nfs_path)

        if not chunks:
            logger.warning(
                "No extractable text/chunks for file_id=%s (nfs_path=%s, "
                "file_type=%s); marking ready with zero chunks",
                file_id,
                nfs_path,
                file_type,
            )
            repositories_db.update_index_status(file_id, "ready", milvus_partition=None)
            return {"file_id": file_id, "status": "ready", "chunks": 0}

        repositories_db.update_index_status(file_id, "chunking")
        texts = [c.text for c in chunks]

        repositories_db.update_index_status(file_id, "embedding")
        # Contextual retrieval (M6a): embed a version of each chunk with a
        # short LLM-generated context sentence prepended, so the embedding
        # vector captures surrounding context the bare chunk text alone
        # wouldn't. Repository-only (not the conversation pipeline below) --
        # it's a one-time cost worth paying for curated/bulk-ingested
        # repositories, not for ad-hoc conversation uploads where the user
        # is actively waiting on the upload to finish. `texts` (stored,
        # used for citations/prompt context) stays the original.
        rf = repositories_db.get_repository_file(file_id)
        document_title = (rf or {}).get("original_name") or file_id
        embed_texts_input = [
            contextualize_chunk(c.text, document_title, c.parent_text) for c in chunks
        ]
        vectors = embed_texts(embed_texts_input, is_query=False)

        chunk_ids = [f"{file_id}_{c.chunk_index}" for c in chunks]
        source_refs = [c.source_ref for c in chunks]

        repositories_db.update_index_status(file_id, "indexing")
        partition_name = milvus_client.insert_chunks(
            conversation_id="",
            file_id=file_id,
            file_type=file_type,
            chunk_ids=chunk_ids,
            source_refs=source_refs,
            texts=texts,
            dense_vectors=vectors,
            partition_name=milvus_client.partition_name_for_repository(repository_id),
        )
        parent_text_db.write_parent_texts(
            _build_parent_text_rows(chunks, chunk_ids, owner_kind="repository", owner_id=repository_id)
        )

        repositories_db.update_index_status(file_id, "ready", milvus_partition=partition_name)
        return {"file_id": file_id, "status": "ready", "chunks": len(chunks)}

    except Exception as exc:
        logger.exception("process_repository_file_task (embedding) failed for file_id=%s", file_id)
        try:
            repositories_db.update_index_status(file_id, "failed", error_message=str(exc))
        except Exception:
            logger.exception("Failed to persist failure status for file_id=%s", file_id)
        raise


def _process_repository_structured_file(self, file_id: str, nfs_path: str, repository_id: str, file_type: str):
    """Repository-owned counterpart of _process_structured_file."""
    try:
        repositories_db.update_index_status(file_id, "parsing")
        sheets = parse_structured(file_type, nfs_path)

        if not sheets:
            logger.warning(
                "No sheets/tables parsed for file_id=%s (nfs_path=%s, "
                "file_type=%s); marking ready with zero sheets",
                file_id,
                nfs_path,
                file_type,
            )
            repositories_db.update_index_status(file_id, "ready", structured_store_ref=None)
            return {"file_id": file_id, "status": "ready", "sheets": 0}

        repositories_db.update_index_status(file_id, "writing")
        store_ref = _write_repository_structured_side_store(repository_id, file_id, sheets)

        repositories_db.update_index_status(file_id, "ready", structured_store_ref=store_ref)
        return {"file_id": file_id, "status": "ready", "sheets": len(sheets), "structured_store_ref": store_ref}

    except Exception as exc:
        logger.exception("process_repository_file_task (structured) failed for file_id=%s", file_id)
        try:
            repositories_db.update_index_status(file_id, "failed", error_message=str(exc))
        except Exception:
            logger.exception("Failed to persist failure status for file_id=%s", file_id)
        raise


@celery_app.task(name="ingestion.process_file", bind=True)
def process_file_task(self, file_id: str, nfs_path: str, conversation_id: str, file_type: str):
    """Full pipeline for one file.

    Dispatches on file_type into one of two pipelines (see CONTRACTS.md):
      - xlsx/csv/json: parse_structured() -> DataFrame(s) -> parquet
        side-store. No embedding, no Milvus at all.
      - pdf/docx/image (everything else): parse_file() -> chunk -> embed ->
        write to Milvus, same as the existing pdf-only pipeline.
    """
    file_type_norm = (file_type or "").lower().lstrip(".")

    if file_type_norm in STRUCTURED_FILE_TYPES:
        return _process_structured_file(self, file_id, nfs_path, conversation_id, file_type_norm)
    return _process_embedding_file(self, file_id, nfs_path, conversation_id, file_type_norm)


def _process_embedding_file(self, file_id: str, nfs_path: str, conversation_id: str, file_type: str):
    """pdf/docx/image pipeline: parse -> chunk -> embed -> write to Milvus.

    Reports its real sub-stages through file_metadata.index_status as it
    moves through them ("parsing" -> "chunking" -> "embedding" ->
    "indexing" -> "ready"/"failed") so the client's upload badge can show
    more than a single opaque "indexing" the whole time -- see
    CONTRACTS.md's index_status enum and client/README.md. These are real
    sequential stages this function already goes through, not invented
    granularity: `index_status == "ready"` is still the only state anything
    else in the system (routing, judges, etc.) checks for, so widening the
    in-progress vocabulary here can't affect that logic.
    """
    try:
        db.update_index_status(file_id, "parsing")
        chunks = parse_file(file_type, nfs_path)

        if not chunks:
            logger.warning(
                "No extractable text/chunks for file_id=%s (nfs_path=%s, "
                "file_type=%s); marking ready with zero chunks",
                file_id,
                nfs_path,
                file_type,
            )
            db.update_index_status(file_id, "ready", milvus_partition=None)
            return {"file_id": file_id, "status": "ready", "chunks": 0}

        db.update_index_status(file_id, "chunking")
        texts = [c.text for c in chunks]

        db.update_index_status(file_id, "embedding")
        vectors = embed_texts(texts, is_query=False)

        chunk_ids = [f"{file_id}_{c.chunk_index}" for c in chunks]
        source_refs = [c.source_ref for c in chunks]

        db.update_index_status(file_id, "indexing")
        partition_name = milvus_client.insert_chunks(
            conversation_id=conversation_id,
            file_id=file_id,
            file_type=file_type,
            chunk_ids=chunk_ids,
            source_refs=source_refs,
            texts=texts,
            dense_vectors=vectors,
        )
        parent_text_db.write_parent_texts(
            _build_parent_text_rows(chunks, chunk_ids, owner_kind="conversation", owner_id=conversation_id)
        )

        db.update_index_status(file_id, "ready", milvus_partition=partition_name)
        return {"file_id": file_id, "status": "ready", "chunks": len(chunks)}

    except Exception as exc:
        logger.exception("process_file_task (embedding) failed for file_id=%s", file_id)
        try:
            db.update_index_status(file_id, "failed", error_message=str(exc))
        except Exception:
            logger.exception("Failed to persist failure status for file_id=%s", file_id)
        raise


def _process_structured_file(self, file_id: str, nfs_path: str, conversation_id: str, file_type: str):
    """xlsx/csv/json pipeline: parse -> DataFrame(s) -> parquet side-store.
    Never touches embeddings or Milvus. Reports "parsing" -> "writing" ->
    "ready"/"failed" through file_metadata.index_status, same rationale as
    the embedding pipeline above.
    """
    try:
        db.update_index_status(file_id, "parsing")
        sheets = parse_structured(file_type, nfs_path)

        if not sheets:
            logger.warning(
                "No sheets/tables parsed for file_id=%s (nfs_path=%s, "
                "file_type=%s); marking ready with zero sheets",
                file_id,
                nfs_path,
                file_type,
            )
            db.update_index_status(file_id, "ready", structured_store_ref=None)
            return {"file_id": file_id, "status": "ready", "sheets": 0}

        db.update_index_status(file_id, "writing")
        store_ref = _write_structured_side_store(conversation_id, file_id, sheets)

        db.update_index_status(file_id, "ready", structured_store_ref=store_ref)
        return {"file_id": file_id, "status": "ready", "sheets": len(sheets), "structured_store_ref": store_ref}

    except Exception as exc:
        logger.exception("process_file_task (structured) failed for file_id=%s", file_id)
        try:
            db.update_index_status(file_id, "failed", error_message=str(exc))
        except Exception:
            logger.exception("Failed to persist failure status for file_id=%s", file_id)
        raise


# ---------------------------------------------------------------------------
# Post-ingest pipeline steps (M7) -- Celery task wrappers around
# app/post_steps.py's pure step logic, so each step can be a link in a
# Celery chain() after process_repository_file_task (see app/main.py's
# ingest_repository). A chain task receives the previous task's return
# value as its first positional argument and (by convention here) passes
# it through unchanged, so the chain's final result is always
# process_repository_file_task's own result dict regardless of which
# post_steps ran.
# ---------------------------------------------------------------------------


@celery_app.task(name="ingestion.post_step.summarize")
def summarize_post_step_task(main_result: dict | None) -> dict | None:
    return post_steps.run_summarize_step(main_result)


@celery_app.task(name="ingestion.post_step.translate")
def translate_post_step_task(main_result: dict | None) -> dict | None:
    return post_steps.run_translate_step(main_result)


# Named registry (CONTRACTS.md "Knowledge repositories" -- pipeline_config's
# "post_steps" list of names maps into this, driving which Celery tasks get
# chained after ingestion -- see app/main.py).
POST_STEP_TASKS = {
    "summarize": summarize_post_step_task,
    "translate": translate_post_step_task,
}
