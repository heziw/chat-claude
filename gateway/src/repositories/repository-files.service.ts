import { BadRequestException, Injectable, Logger } from '@nestjs/common';
import * as fs from 'fs/promises';
import {
  FileDownloadStream,
  IngestionClient,
  IngestStatusResponse,
  RepositoryIngestResponse,
} from '../common/http/ingestion.client';

/**
 * Mirrors FilesService, but for repository-owned bulk ingestion: either a
 * batch of uploaded files, or a server-local folder_path (non-recursive) --
 * exactly one of the two, enforced here before the multipart/form-data
 * request even reaches ingestion-service.
 */
@Injectable()
export class RepositoryFilesService {
  private readonly logger = new Logger(RepositoryFilesService.name);

  constructor(private readonly ingestionClient: IngestionClient) {}

  async ingest(
    repositoryId: string,
    files: Express.Multer.File[] | undefined,
    folderPath: string | undefined,
  ): Promise<RepositoryIngestResponse> {
    const hasFiles = !!files && files.length > 0;
    if (hasFiles === !!folderPath) {
      throw new BadRequestException(
        'Provide exactly one of: files (multipart field "files") or folder_path',
      );
    }

    if (folderPath) {
      return this.ingestionClient.ingestRepositoryFolder(repositoryId, folderPath);
    }

    try {
      return await this.ingestionClient.ingestRepositoryFiles(
        repositoryId,
        files!.map((file) => ({
          filePath: file.path,
          originalName: file.originalname,
          mimeType: file.mimetype,
        })),
      );
    } finally {
      await Promise.all(
        files!.map((file) =>
          fs.unlink(file.path).catch((err) => {
            this.logger.warn(`Failed to remove temp upload ${file.path}: ${err.message}`);
          }),
        ),
      );
    }
  }

  async list(repositoryId: string): Promise<{ files: Record<string, unknown>[] }> {
    return this.ingestionClient.listRepositoryFiles(repositoryId);
  }

  async getStatus(repositoryId: string, fileId: string): Promise<IngestStatusResponse> {
    return this.ingestionClient.getRepositoryFileStatus(repositoryId, fileId);
  }

  async download(repositoryId: string, fileId: string): Promise<FileDownloadStream> {
    return this.ingestionClient.downloadRepositoryFile(repositoryId, fileId);
  }
}
