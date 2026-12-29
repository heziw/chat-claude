"""Centralized configuration for ingestion-service, loaded from env vars.

See /home/hezi/claude/chat/shared/CONTRACTS.md for the authoritative list of
env vars shared across services, and /home/hezi/claude/chat/.env.example for
local-dev defaults.
"""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Core infra
    MSSQL_HOST: str = "localhost"
    MSSQL_PORT: int = 1433
    MSSQL_DATABASE: str = "chatdb"
    MSSQL_USER: str = "sa"
    MSSQL_PASSWORD: str = "ChatApp!Dev123"
    MILVUS_HOST: str = "localhost"
    MILVUS_PORT: int = 19530
    REDIS_URL: str = "redis://localhost:6379/0"
    NFS_ROOT_PATH: str = "./data/nfs-raw-files"

    # Mock mode / vLLM endpoints
    MOCK_LLM: bool = True
    VLLM_GENERATION_URL: str = "http://localhost:9000/v1"
    # Used by app/context_enrichment.py (contextual retrieval, M6a) for its
    # one real-mode LLM call per chunk. Same model/endpoint retrieval-
    # orchestrator uses for generation -- contextualizing a chunk is a
    # small generation-style task, not something that needs its own model.
    VLLM_GENERATION_MODEL: str = "muse30b"
    VLLM_EMBED_URL: str = "http://localhost:9001/v1"
    VLLM_RERANK_URL: str = "http://localhost:9002/v1"
    VLLM_ROUTER_URL: str = "http://localhost:9003/v1"
    VLLM_VISION_URL: str = "http://localhost:9004/v1"
    # Model name for the vision-capable model behind VLLM_VISION_URL, used
    # to caption embedded images found on PDF pages that also have real
    # extracted text (see app/vision.py, app/parsing.py's
    # _caption_embedded_images). A separate deployment from
    # VLLM_GENERATION_MODEL since there's no guarantee the main generation
    # model is itself multimodal -- same reasoning as retrieval-
    # orchestrator's identically-named setting.
    VLLM_VISION_MODEL: str = "vision"

    # Chunking knobs
    CHUNK_SIZE_WORDS: int = 500
    CHUNK_OVERLAP_WORDS: int = 50

    # Embedding dim per CONTRACTS.md (intfloat/multilingual-e5-large)
    EMBED_DIM: int = 1024

    # Milvus collection/index naming
    MILVUS_COLLECTION: str = "doc_chunks"

    # Post-ingest pipeline steps (M7, see app/post_steps.py): "summarize"
    # calls summarization-service's existing /summarize + poll, same
    # pattern/timeouts as retrieval-orchestrator's summarization_client.py.
    SUMMARIZATION_SERVICE_URL: str = "http://localhost:8003"
    HTTP_TIMEOUT_SECONDS: float = 60.0
    SUMMARIZE_POLL_INTERVAL_SECONDS: float = 1.0
    SUMMARIZE_POLL_TIMEOUT_SECONDS: float = 60.0


settings = Settings()
