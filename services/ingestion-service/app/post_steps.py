"""Post-ingest pipeline steps (M7): a small named-step registry, chained
after the main embedding task via Celery's native chain() -- see
app/main.py's ingest_repository endpoint. Driven by
knowledge_repositories.pipeline_config's "post_steps" list (e.g.
["summarize", "translate"]) -- see CONTRACTS.md "Knowledge repositories".

Each step is its own Celery task named in POST_STEP_TASKS, so
chain(process_repository_file_task.s(...), *[POST_STEP_TASKS[n].s() for n in post_steps])
builds the full pipeline: each task receives the previous task's return
value and passes it along unchanged, so the chain's final result is always
process_repository_file_task's own result dict.

Each step no-ops (best-effort, never fails the chain) if the main task
didn't reach "ready" with chunks > 0 -- same "best-effort enrichment never
fails ingestion" policy as app/vision.py's caption failures.
"""
from __future__ import annotations

import logging

from app import milvus_client, repositories_db, summarization_client
from app.translation import translate_text

logger = logging.getLogger(__name__)


def _should_run(main_result: dict | None) -> bool:
    return bool(main_result) and main_result.get("status") == "ready" and main_result.get("chunks", 0) > 0


def run_summarize_step(main_result: dict | None) -> dict | None:
    """Summarize the whole file via summarization-service's existing
    /summarize endpoint (which already resolves repository-owned file_ids,
    see M5's repositories_db.resolve_file), writing the result to
    repository_files.summary.
    """
    if not _should_run(main_result):
        return main_result
    file_id = main_result["file_id"]
    try:
        summary = summarization_client.summarize_and_wait(file_id)
        repositories_db.update_summary(file_id, summary)
    except Exception as exc:
        logger.warning("summarize post-step failed for file_id=%s: %s", file_id, exc)
    return main_result


def run_translate_step(main_result: dict | None) -> dict | None:
    """Translate the whole file's text (fetched from its Milvus partition),
    writing the result to repository_files.translated_text.
    """
    if not _should_run(main_result):
        return main_result
    file_id = main_result["file_id"]
    try:
        rf = repositories_db.get_repository_file(file_id)
        partition_name = (rf or {}).get("milvus_partition")
        if not partition_name:
            logger.warning("translate post-step: file_id=%s has no milvus_partition yet", file_id)
            return main_result
        full_text = milvus_client.fetch_full_text(partition_name, file_id)
        translated = translate_text(full_text)
        repositories_db.update_translated_text(file_id, translated)
    except Exception as exc:
        logger.warning("translate post-step failed for file_id=%s: %s", file_id, exc)
    return main_result


# Named registry (CONTRACTS.md "Knowledge repositories" -- the flexibility
# the user asked for is this small named-step list, not an agent framework).
POST_STEP_RUNNERS = {
    "summarize": run_summarize_step,
    "translate": run_translate_step,
}
