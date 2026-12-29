import {
  Body,
  Controller,
  Get,
  Param,
  ParseUUIDPipe,
  Post,
  Res,
  UploadedFiles,
  UseGuards,
  UseInterceptors,
} from '@nestjs/common';
import { Response } from 'express';
import { FilesInterceptor } from '@nestjs/platform-express';
import { CurrentUser } from '../auth/current-user.decorator';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { AuthenticatedUser } from '../auth/jwt-payload.interface';
import { IngestStatusResponse, RepositoryIngestResponse } from '../common/http/ingestion.client';
import { RepositoryFilesService } from './repository-files.service';
import { RepositoriesService } from './repositories.service';

@Controller('repositories/:id/files')
@UseGuards(JwtAuthGuard)
export class RepositoryFilesController {
  constructor(
    private readonly repositoryFilesService: RepositoryFilesService,
    private readonly repositoriesService: RepositoriesService,
  ) {}

  @Post()
  @UseInterceptors(FilesInterceptor('files'))
  async ingest(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) repositoryId: string,
    @UploadedFiles() files: Express.Multer.File[] | undefined,
    @Body('folder_path') folderPath?: string,
  ): Promise<RepositoryIngestResponse> {
    await this.repositoriesService.getAccessible(repositoryId, user.sub);
    return this.repositoryFilesService.ingest(repositoryId, files, folderPath);
  }

  @Get()
  async list(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) repositoryId: string,
  ): Promise<{ files: Record<string, unknown>[] }> {
    await this.repositoriesService.getAccessible(repositoryId, user.sub);
    return this.repositoryFilesService.list(repositoryId);
  }

  @Get(':fileId/status')
  async status(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) repositoryId: string,
    @Param('fileId') fileId: string,
  ): Promise<IngestStatusResponse> {
    await this.repositoriesService.getAccessible(repositoryId, user.sub);
    return this.repositoryFilesService.getStatus(repositoryId, fileId);
  }

  /** M8 "view original document" -- see FilesController.download's
   * identical shape for conversation-owned files. */
  @Get(':fileId/download')
  async download(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) repositoryId: string,
    @Param('fileId') fileId: string,
    @Res({ passthrough: false }) res: Response,
  ): Promise<void> {
    await this.repositoriesService.getAccessible(repositoryId, user.sub);
    const { stream, contentType, contentDisposition } = await this.repositoryFilesService.download(
      repositoryId,
      fileId,
    );
    res.setHeader('Content-Type', contentType);
    if (contentDisposition) res.setHeader('Content-Disposition', contentDisposition);
    stream.pipe(res);
  }
}
