import { HttpException, Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import axios, { AxiosInstance } from 'axios';
import FormData from 'form-data';
import * as fs from 'fs';
import { Readable } from 'stream';

export interface IngestResponse {
  task_id: string;
  file_id: string;
}

export interface IngestStatusResponse {
  // In-progress vocabulary is intentionally open-ended (see CONTRACTS.md) --
  // only "ready"/"failed" are ever branched on; passed through to the
  // client as-is for display.
  status: string;
  file_id: string;
  error?: string | null;
}

export interface RepositoryIngestAccepted {
  file_id: string;
  task_id: string;
  original_name: string;
}

export interface RepositoryIngestRejected {
  original_name: string;
  error: string;
}

export interface RepositoryIngestResponse {
  accepted: RepositoryIngestAccepted[];
  rejected: RepositoryIngestRejected[];
}

/** M8 "view original document": a raw file stream + the headers
 * ingestion-service set (Content-Type, Content-Disposition: inline) for
 * the gateway controller to pipe straight through to the HTTP response. */
export interface FileDownloadStream {
  stream: Readable;
  contentType: string;
  contentDisposition?: string;
}

/**
 * Client for ingestion-service (:8000). See shared/CONTRACTS.md.
 */
@Injectable()
export class IngestionClient {
  private readonly logger = new Logger(IngestionClient.name);
  private readonly http: AxiosInstance;

  constructor(private readonly config: ConfigService) {
    const baseURL = this.config.get<string>(
      'INGESTION_SERVICE_URL',
      'http://localhost:8000',
    );
    this.http = axios.create({ baseURL });
  }

  /**
   * Streams a file from disk to `POST /ingest` as multipart/form-data.
   * `filePath` is the path written to disk by multer's diskStorage; the
   * caller owns cleanup of that temp file.
   */
  async ingestFile(
    filePath: string,
    originalName: string,
    mimeType: string,
    conversationId: string,
  ): Promise<IngestResponse> {
    const form = new FormData();
    form.append('file', fs.createReadStream(filePath), {
      filename: originalName,
      contentType: mimeType,
    });
    form.append('conversation_id', conversationId);

    const response = await this.http.post<IngestResponse>('/ingest', form, {
      headers: form.getHeaders(),
      maxContentLength: Infinity,
      maxBodyLength: Infinity,
    });
    return response.data;
  }

  async getStatus(taskId: string): Promise<IngestStatusResponse> {
    const response = await this.http.get<IngestStatusResponse>(
      `/ingest/${taskId}/status`,
    );
    return response.data;
  }

  async downloadConversationFile(fileId: string): Promise<FileDownloadStream> {
    const response = await this.http.get(`/files/${fileId}/download`, {
      responseType: 'stream',
    });
    return {
      stream: response.data as Readable,
      contentType: (response.headers['content-type'] as string) ?? 'application/octet-stream',
      contentDisposition: response.headers['content-disposition'] as string | undefined,
    };
  }

  async deleteConversationFiles(conversationId: string): Promise<void> {
    try {
      await this.http.delete(`/conversations/${conversationId}/files`);
    } catch (err: any) {
      // The conversation row is already gone from Postgres by the time this
      // runs (or is about to be) — log and continue rather than blocking the
      // user-facing delete on the ingestion service being reachable. Orphaned
      // Milvus/NFS data will still be swept by the retention-sweeper.
      this.logger.error(
        `Failed to clean up ingestion-service data for conversation ${conversationId}: ${err.message}`,
      );
    }
  }

  /**
   * Streams one or more files from disk to
   * `POST /repositories/:id/ingest` as multipart/form-data (field name
   * "files", repeated). Mirrors ingestFile() above.
   */
  async ingestRepositoryFiles(
    repositoryId: string,
    uploads: { filePath: string; originalName: string; mimeType: string }[],
  ): Promise<RepositoryIngestResponse> {
    const form = new FormData();
    for (const upload of uploads) {
      form.append('files', fs.createReadStream(upload.filePath), {
        filename: upload.originalName,
        contentType: upload.mimeType,
      });
    }

    try {
      const response = await this.http.post<RepositoryIngestResponse>(
        `/repositories/${repositoryId}/ingest`,
        form,
        {
          headers: form.getHeaders(),
          maxContentLength: Infinity,
          maxBodyLength: Infinity,
        },
      );
      return response.data;
    } catch (err: any) {
      throw this.translateIngestError(err);
    }
  }

  /**
   * Server-local bulk ingestion: ingestion-service enumerates folderPath
   * itself (non-recursive) and copies each file in -- see
   * CONTRACTS.md's "Knowledge repositories" section.
   */
  async ingestRepositoryFolder(
    repositoryId: string,
    folderPath: string,
  ): Promise<RepositoryIngestResponse> {
    const form = new FormData();
    form.append('folder_path', folderPath);

    try {
      const response = await this.http.post<RepositoryIngestResponse>(
        `/repositories/${repositoryId}/ingest`,
        form,
        { headers: form.getHeaders() },
      );
      return response.data;
    } catch (err: any) {
      throw this.translateIngestError(err);
    }
  }

  /**
   * ingestion-service's own input validation (e.g. the folder_path
   * path-traversal check) returns a 4xx with a {detail} body. Without this,
   * axios throws on any non-2xx and NestJS's default exception filter turns
   * the uncaught error into an opaque 500 -- the caller never sees why the
   * request was rejected. Re-throws 5xx/network errors as-is.
   */
  private translateIngestError(err: any): unknown {
    const status = err?.response?.status;
    const detail = err?.response?.data?.detail;
    if (typeof status === 'number' && status < 500) {
      return new HttpException(detail ?? 'Invalid ingestion request', status);
    }
    return err;
  }

  async getRepositoryFileStatus(
    repositoryId: string,
    fileId: string,
  ): Promise<IngestStatusResponse> {
    const response = await this.http.get<IngestStatusResponse>(
      `/repositories/${repositoryId}/files/${fileId}/status`,
    );
    return response.data;
  }

  async downloadRepositoryFile(repositoryId: string, fileId: string): Promise<FileDownloadStream> {
    const response = await this.http.get(
      `/repositories/${repositoryId}/files/${fileId}/download`,
      { responseType: 'stream' },
    );
    return {
      stream: response.data as Readable,
      contentType: (response.headers['content-type'] as string) ?? 'application/octet-stream',
      contentDisposition: response.headers['content-disposition'] as string | undefined,
    };
  }

  async listRepositoryFiles(
    repositoryId: string,
  ): Promise<{ files: Record<string, unknown>[] }> {
    const response = await this.http.get<{ files: Record<string, unknown>[] }>(
      `/repositories/${repositoryId}/files`,
    );
    return response.data;
  }

  async deleteRepository(repositoryId: string): Promise<void> {
    try {
      await this.http.delete(`/repositories/${repositoryId}`);
    } catch (err: any) {
      // Same "best-effort, don't block the DB delete" shape as
      // deleteConversationFiles above.
      this.logger.error(
        `Failed to clean up ingestion-service data for repository ${repositoryId}: ${err.message}`,
      );
    }
  }
}
