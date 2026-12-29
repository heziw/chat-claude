"""Milvus connection + collection/partition management for doc_chunks.

Schema (see shared/CONTRACTS.md):
    chunk_id          VARCHAR(64)   primary key, "<file_id>_<chunk_index>"
    conversation_id   VARCHAR(36)
    file_id           VARCHAR(36)
    file_type         VARCHAR(16)
    source_ref        VARCHAR(256)  e.g. "עמוד 12"
    text              VARCHAR(8192)
    dense_vector      FLOAT_VECTOR(1024)

NOTE on sparse_vector: CONTRACTS.md also specifies a `sparse_vector`
SPARSE_FLOAT_VECTOR field (BM25-style term weights) for future hybrid
search. We deliberately OMIT it in this phase: SPARSE_FLOAT_VECTOR support
varies across pymilvus/Milvus versions and wiring up a real BM25/sparse
encoder is out of scope for the PDF-only ingestion pipeline being built
here. Whoever adds hybrid search later should add the `sparse_vector`
field to COLLECTION_FIELDS below, add a sparse index, and backfill/re-embed
existing chunks.

Partition naming: `conv_<conversation_id without dashes>` for conversation-
owned chunks, `repo_<repository_id without dashes>` for repository-owned
chunks (Milvus partition names can't contain dashes). Repository-owned
chunks store `conversation_id=""` -- there deliberately is no separate
Milvus schema field for repository_id; partition name + file_id fully carry
repository identity (see CONTRACTS.md's "Knowledge repositories" section for
why: the pinned Milvus 2.4.9 server + the synchronous pymilvus API used here
have no supported way to add a field to an existing collection).
"""
from __future__ import annotations

import logging

from pymilvus import (
    Collection,
    CollectionSchema,
    DataType,
    FieldSchema,
    connections,
    utility,
)

from app.config import settings

logger = logging.getLogger(__name__)

_CONNECTION_ALIAS = "default"
_CONNECTED = False


def partition_name_for(conversation_id: str) -> str:
    return f"conv_{conversation_id.replace('-', '')}"


def partition_name_for_repository(repository_id: str) -> str:
    return f"repo_{repository_id.replace('-', '')}"


def connect() -> None:
    global _CONNECTED
    if _CONNECTED:
        return
    connections.connect(
        alias=_CONNECTION_ALIAS,
        host=settings.MILVUS_HOST,
        port=str(settings.MILVUS_PORT),
    )
    _CONNECTED = True
    logger.info("Connected to Milvus at %s:%s", settings.MILVUS_HOST, settings.MILVUS_PORT)


def _build_schema() -> CollectionSchema:
    fields = [
        FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=64, is_primary=True),
        FieldSchema(name="conversation_id", dtype=DataType.VARCHAR, max_length=36),
        FieldSchema(name="file_id", dtype=DataType.VARCHAR, max_length=36),
        FieldSchema(name="file_type", dtype=DataType.VARCHAR, max_length=16),
        FieldSchema(name="source_ref", dtype=DataType.VARCHAR, max_length=256),
        FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=8192),
        FieldSchema(
            name="dense_vector",
            dtype=DataType.FLOAT_VECTOR,
            dim=settings.EMBED_DIM,
        ),
        # sparse_vector intentionally omitted - see module docstring.
    ]
    return CollectionSchema(fields=fields, description="RAG document chunks (dense-only, phase 1)")


def ensure_collection() -> Collection:
    """Create the doc_chunks collection (+ HNSW cosine index) if missing,
    and return a usable Collection handle.
    """
    connect()
    name = settings.MILVUS_COLLECTION
    if not utility.has_collection(name):
        schema = _build_schema()
        collection = Collection(name=name, schema=schema)
        collection.create_index(
            field_name="dense_vector",
            index_params={
                "index_type": "HNSW",
                "metric_type": "COSINE",
                "params": {"M": 16, "efConstruction": 200},
            },
        )
        logger.info("Created Milvus collection '%s' with HNSW/cosine index", name)
    else:
        collection = Collection(name=name)
    return collection


def ensure_partition(collection: Collection, partition_name: str) -> None:
    if not collection.has_partition(partition_name):
        collection.create_partition(partition_name)
        logger.info("Created Milvus partition '%s'", partition_name)


def insert_chunks(
    conversation_id: str,
    file_id: str,
    file_type: str,
    chunk_ids: list[str],
    source_refs: list[str],
    texts: list[str],
    dense_vectors: list[list[float]],
    partition_name: str | None = None,
) -> str:
    """Insert chunks for one file into a partition.

    By default inserts into the conversation's own partition
    (conv_<conversation_id>), same as before. Pass an explicit
    partition_name (e.g. repo_<repository_id>, via
    partition_name_for_repository) to insert into a repository's partition
    instead -- callers doing that pass conversation_id="" since the chunk
    has no owning conversation. Returns the partition name used.
    """
    collection = ensure_collection()
    if partition_name is None:
        partition_name = partition_name_for(conversation_id)
    ensure_partition(collection, partition_name)

    n = len(chunk_ids)
    data = [
        chunk_ids,
        [conversation_id] * n,
        [file_id] * n,
        [file_type] * n,
        source_refs,
        texts,
        dense_vectors,
    ]
    collection.insert(data, partition_name=partition_name)
    collection.flush()
    logger.info("Inserted %d chunks for file_id=%s into partition=%s", n, file_id, partition_name)
    return partition_name


def drop_partition_by_name(partition_name: str) -> None:
    """Drop a Milvus partition by its already-computed name. No-op if the
    collection or partition doesn't exist. Shared tail of drop_partition /
    drop_repository_partition below.
    """
    connect()
    name = settings.MILVUS_COLLECTION
    if not utility.has_collection(name):
        return
    collection = Collection(name=name)
    if collection.has_partition(partition_name):
        try:
            collection.release()
        except Exception:
            pass
        collection.drop_partition(partition_name)
        logger.info("Dropped Milvus partition '%s'", partition_name)


def drop_partition(conversation_id: str) -> None:
    """Drop the Milvus partition for a conversation (used on conversation
    deletion / retention sweep)."""
    drop_partition_by_name(partition_name_for(conversation_id))


def drop_repository_partition(repository_id: str) -> None:
    """Drop the Milvus partition for a repository (used on repository
    deletion)."""
    drop_partition_by_name(partition_name_for_repository(repository_id))


def fetch_full_text(partition_name: str, file_id: str) -> str:
    """Fetch every chunk for `file_id` in `partition_name`, ordered by
    their true numeric chunk index, and join them into one string -- used
    by the "translate" post-ingest step (app/post_steps.py) to translate
    the whole document rather than chunk-by-chunk. Mirrors summarization-
    service's app/milvus_reader.py:fetch_chunks_for_file (same "read every
    chunk for a file, in order" need, duplicated per this codebase's
    per-service module convention). Returns "" (never raises) if the
    collection/partition doesn't exist or has no matching chunks.
    """
    connect()
    name = settings.MILVUS_COLLECTION
    if not utility.has_collection(name):
        return ""
    collection = Collection(name=name)
    if not collection.has_partition(partition_name):
        return ""
    collection.load()

    rows = collection.query(
        expr=f'file_id == "{file_id}"',
        output_fields=["chunk_id", "text"],
        partition_names=[partition_name],
        limit=16384,
    )

    def _chunk_index(chunk_id: str) -> int:
        try:
            return int(chunk_id.rsplit("_", 1)[-1])
        except (ValueError, AttributeError):
            return 0

    rows.sort(key=lambda r: _chunk_index(r.get("chunk_id") or ""))
    return "\n\n".join(r.get("text") or "" for r in rows)
