"""ingestion-service FastAPI app.

Endpoints (see shared/CONTRACTS.md):
    POST   /ingest
    GET    /ingest/{task_id}/status
    DELETE /conversations/{conversation_id}/files
    GET    /files/{file_id}/download
    POST   /repositories/{repository_id}/ingest
    GET    /repositories/{repository_id}/files
    GET    /repositories/{repository_id}/files/{file_id}/status
    GET    /repositories/{repository_id}/files/{file_id}/download
    DELETE /repositories/{repository_id}
"""
from __future__ import annotations

import logging
import mimetypes
import shutil
import uuid
from pathlib import Path

from celery import chain
from celery.result import AsyncResult
from fastapi import File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi_offline import FastAPIOffline

from app import db, milvus_client, repositories_db
from app.config import settings
from app.tasks import (
    POST_STEP_TASKS,
    celery_app,
    lookup_file_id_for_task,
    process_file_task,
    process_repository_file_task,
    remember_task_file,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPIOffline(title="ingestion-service", version="0.1.0")


def _file_type_from_name(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    return suffix or "unknown"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ingest", status_code=202)
async def ingest(file: UploadFile = File(...), conversation_id: str = Form(...)):
    """Save the uploaded file to NFS, create a file_metadata row
    (index_status='pending'), kick off the async Celery pipeline, and
    return immediately with {task_id, file_id}.
    """
    file_type = _file_type_from_name(file.filename or "")

    conv_dir = Path(settings.NFS_ROOT_PATH) / conversation_id
    conv_dir.mkdir(parents=True, exist_ok=True)

    unique_name = f"{uuid.uuid4()}_{file.filename}"
    dest_path = conv_dir / unique_name

    size_bytes = 0
    try:
        with dest_path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                out.write(chunk)
                size_bytes += len(chunk)
    finally:
        await file.close()

    try:
        file_id = db.create_file_metadata(
            conversation_id=conversation_id,
            original_name=file.filename or unique_name,
            file_type=file_type,
            nfs_path=str(dest_path),
            size_bytes=size_bytes,
        )
    except Exception as exc:
        logger.exception("Failed to create file_metadata row")
        # Clean up the orphaned file on disk since we couldn't record it.
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Failed to record file metadata: {exc}") from exc

    task = process_file_task.delay(
        file_id=file_id,
        nfs_path=str(dest_path),
        conversation_id=conversation_id,
        file_type=file_type,
    )
    remember_task_file(task.id, file_id)

    return {"task_id": task.id, "file_id": file_id}


@app.get("/ingest/{task_id}/status")
def ingest_status(task_id: str):
    file_id = lookup_file_id_for_task(task_id)
    if file_id is None:
        raise HTTPException(status_code=404, detail="Unknown task_id")

    fm = db.get_file_metadata(file_id)
    if fm is None:
        raise HTTPException(status_code=404, detail="file_metadata row not found")

    status = fm["index_status"]
    error = fm.get("error_message")

    # Cross-check against Celery's own task state in case the worker died
    # before it could persist a 'failed' status to MSSQL.
    result = AsyncResult(task_id, app=celery_app)
    if result.state == "FAILURE" and status != "failed":
        status = "failed"
        error = error or str(result.result)

    return {"status": status, "file_id": file_id, "error": error}


@app.delete("/conversations/{conversation_id}/files")
def delete_conversation_files(conversation_id: str):
    """Delete the Milvus partition, the conversation's NFS directory, and
    the related file_metadata rows for a conversation. Used both by the
    retention-sweeper and by manual deletion via the gateway.
    """
    errors = []

    try:
        milvus_client.drop_partition(conversation_id)
    except Exception as exc:
        logger.exception("Failed to drop Milvus partition for conversation %s", conversation_id)
        errors.append(f"milvus: {exc}")

    conv_dir = Path(settings.NFS_ROOT_PATH) / conversation_id
    try:
        if conv_dir.exists():
            shutil.rmtree(conv_dir)
    except Exception as exc:
        logger.exception("Failed to remove NFS directory for conversation %s", conversation_id)
        errors.append(f"nfs: {exc}")

    deleted_rows = 0
    try:
        deleted_rows = db.delete_files_for_conversation(conversation_id)
    except Exception as exc:
        logger.exception("Failed to delete file_metadata rows for conversation %s", conversation_id)
        errors.append(f"mssql: {exc}")

    if errors:
        return JSONResponse(
            status_code=500,
            content={"deleted_rows": deleted_rows, "errors": errors},
        )
    return {"deleted_rows": deleted_rows}


def _file_response(nfs_path: str, original_name: str) -> FileResponse:
    """Shared tail for both download endpoints (M8, "view original
    document" -- see CONTRACTS.md "Knowledge repositories"): stream the
    file from disk with Content-Disposition: inline (so a browser renders
    a PDF/image in a new tab rather than forcing a save-as dialog) and a
    guessed Content-Type from the original filename.
    """
    path = Path(nfs_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"File not found on disk: {nfs_path}")
    media_type, _ = mimetypes.guess_type(original_name)
    return FileResponse(
        path,
        media_type=media_type or "application/octet-stream",
        filename=original_name,
        content_disposition_type="inline",
    )


@app.get("/files/{file_id}/download")
def download_conversation_file(file_id: str):
    fm = db.get_file_metadata(file_id)
    if fm is None:
        raise HTTPException(status_code=404, detail=f"file_id {file_id} not found in file_metadata")
    return _file_response(fm["nfs_path"], fm["original_name"])


@app.post("/repositories/{repository_id}/ingest", status_code=202)
async def ingest_repository(
    repository_id: str,
    files: list[UploadFile] = File(default_factory=list),
    folder_path: str | None = Form(None),
):
    """Bulk-ingest into a repository, via either uploaded files or a
    server-local folder_path (non-recursive) -- exactly one of the two, not
    both/neither (400 otherwise). See CONTRACTS.md's "Knowledge
    repositories" section / the M2 implementation plan.

    folder_path must resolve under NFS_ROOT_PATH (path-traversal defense);
    its files are copied (not referenced in place) into
    NFS_ROOT_PATH/repositories/<repository_id>/, same "copy, don't
    reference" policy as the existing /ingest endpoint.

    Returns 202 with {accepted: [...], rejected: [...]} rather than failing
    the whole request if some files in a folder/batch can't be read --
    partial success is expected at this scale.
    """
    has_files = any(f.filename for f in files)
    if has_files == bool(folder_path):
        raise HTTPException(
            status_code=400,
            detail="Provide exactly one of: files (multipart) or folder_path (form field)",
        )

    repo_dir = Path(settings.NFS_ROOT_PATH) / "repositories" / repository_id
    repo_dir.mkdir(parents=True, exist_ok=True)

    accepted: list[dict] = []
    rejected: list[dict] = []

    # Post-ingest pipeline steps (M7): read once per request (same
    # repository for every file being ingested here), not per file.
    post_step_names = repositories_db.get_pipeline_config(repository_id).get("post_steps") or []
    post_step_tasks = [POST_STEP_TASKS[name] for name in post_step_names if name in POST_STEP_TASKS]

    def _dispatch(file_id: str, dest_path: Path, file_type: str) -> str:
        main_task = process_repository_file_task.s(
            file_id=file_id,
            nfs_path=str(dest_path),
            repository_id=repository_id,
            file_type=file_type,
        )
        if post_step_tasks:
            workflow = chain(main_task, *[t.s() for t in post_step_tasks])
            async_result = workflow.apply_async()
        else:
            async_result = main_task.apply_async()
        remember_task_file(async_result.id, file_id)
        return async_result.id

    if folder_path:
        source_dir = Path(folder_path).resolve()
        allowed_root = Path(settings.NFS_ROOT_PATH).resolve()
        if source_dir != allowed_root and allowed_root not in source_dir.parents:
            raise HTTPException(
                status_code=400,
                detail=f"folder_path must resolve under NFS_ROOT_PATH ({allowed_root})",
            )
        if not source_dir.is_dir():
            raise HTTPException(status_code=400, detail=f"folder_path is not a directory: {source_dir}")

        for entry in sorted(source_dir.iterdir()):
            if not entry.is_file():
                continue
            file_type = _file_type_from_name(entry.name)
            dest_path = repo_dir / f"{uuid.uuid4()}_{entry.name}"
            try:
                shutil.copy2(entry, dest_path)
                size_bytes = dest_path.stat().st_size
                file_id = repositories_db.create_repository_file(
                    repository_id=repository_id,
                    original_name=entry.name,
                    file_type=file_type,
                    nfs_path=str(dest_path),
                    size_bytes=size_bytes,
                )
                task_id = _dispatch(file_id, dest_path, file_type)
                accepted.append({"file_id": file_id, "task_id": task_id, "original_name": entry.name})
            except Exception as exc:
                logger.exception("Failed to ingest '%s' from folder_path", entry)
                dest_path.unlink(missing_ok=True)
                rejected.append({"original_name": entry.name, "error": str(exc)})
    else:
        for upload in files:
            if not upload.filename:
                continue
            file_type = _file_type_from_name(upload.filename)
            dest_path = repo_dir / f"{uuid.uuid4()}_{upload.filename}"
            size_bytes = 0
            try:
                with dest_path.open("wb") as out:
                    while chunk := await upload.read(1024 * 1024):
                        out.write(chunk)
                        size_bytes += len(chunk)
            finally:
                await upload.close()

            try:
                file_id = repositories_db.create_repository_file(
                    repository_id=repository_id,
                    original_name=upload.filename,
                    file_type=file_type,
                    nfs_path=str(dest_path),
                    size_bytes=size_bytes,
                )
                task_id = _dispatch(file_id, dest_path, file_type)
                accepted.append({"file_id": file_id, "task_id": task_id, "original_name": upload.filename})
            except Exception as exc:
                logger.exception("Failed to ingest uploaded file '%s'", upload.filename)
                dest_path.unlink(missing_ok=True)
                rejected.append({"original_name": upload.filename, "error": str(exc)})

    return {"accepted": accepted, "rejected": rejected}


@app.get("/repositories/{repository_id}/files")
def get_repository_files(repository_id: str):
    return {"files": repositories_db.list_repository_files(repository_id)}


@app.get("/repositories/{repository_id}/files/{file_id}/status")
def repository_file_status(repository_id: str, file_id: str):
    rf = repositories_db.get_repository_file(file_id)
    if rf is None or rf["repository_id"] != repository_id:
        raise HTTPException(status_code=404, detail="repository_files row not found")

    return {"status": rf["index_status"], "file_id": file_id, "error": rf.get("error_message")}


@app.get("/repositories/{repository_id}/files/{file_id}/download")
def download_repository_file(repository_id: str, file_id: str):
    rf = repositories_db.get_repository_file(file_id)
    if rf is None or rf["repository_id"] != repository_id:
        raise HTTPException(status_code=404, detail="repository_files row not found")
    return _file_response(rf["nfs_path"], rf["original_name"])


@app.delete("/repositories/{repository_id}")
def delete_repository(repository_id: str):
    """Drops the Milvus partition and the repository's NFS directory.
    Called by the gateway's RepositoriesService.delete() before it removes
    the MSSQL row (whose ON DELETE CASCADE handles repository_files /
    repository_access rows) -- mirrors DELETE /conversations/{id}/files.
    """
    errors = []

    try:
        milvus_client.drop_repository_partition(repository_id)
    except Exception as exc:
        logger.exception("Failed to drop Milvus partition for repository %s", repository_id)
        errors.append(f"milvus: {exc}")

    repo_dir = Path(settings.NFS_ROOT_PATH) / "repositories" / repository_id
    try:
        if repo_dir.exists():
            shutil.rmtree(repo_dir)
    except Exception as exc:
        logger.exception("Failed to remove NFS directory for repository %s", repository_id)
        errors.append(f"nfs: {exc}")

    if errors:
        return JSONResponse(status_code=500, content={"errors": errors})
    return {"status": "ok"}
