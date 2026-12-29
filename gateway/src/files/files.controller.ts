import {
  Controller,
  Get,
  Param,
  ParseUUIDPipe,
  Post,
  Query,
  Res,
  UploadedFile,
  UseGuards,
  UseInterceptors,
} from '@nestjs/common';
import { Response } from 'express';
import { FileInterceptor } from '@nestjs/platform-express';
import { CurrentUser } from '../auth/current-user.decorator';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { AuthenticatedUser } from '../auth/jwt-payload.interface';
import { IngestStatusResponse } from '../common/http/ingestion.client';
import { ConversationsService } from '../conversations/conversations.service';
import { FilesService, UploadResult } from './files.service';

@Controller('conversations/:id/files')
@UseGuards(JwtAuthGuard)
export class FilesController {
  constructor(
    private readonly filesService: FilesService,
    private readonly conversationsService: ConversationsService,
  ) {}

  @Post()
  @UseInterceptors(FileInterceptor('file'))
  async upload(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) conversationId: string,
    @UploadedFile() file: Express.Multer.File,
  ): Promise<UploadResult> {
    await this.conversationsService.getOwned(conversationId, user.sub);
    const result = await this.filesService.uploadFile(conversationId, file);
    await this.conversationsService.touchLastActive(conversationId);
    return result;
  }

  @Get(':fileId/status')
  async status(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) conversationId: string,
    @Param('fileId') fileId: string,
    @Query('taskId') taskId?: string,
  ): Promise<IngestStatusResponse> {
    await this.conversationsService.getOwned(conversationId, user.sub);
    return this.filesService.getStatus(fileId, taskId);
  }

  /** M8 "view original document": streams the original file back
   * inline (not force-downloaded) so the client can open it in a new tab.
   * Ownership-checked like every other endpoint on this controller. */
  @Get(':fileId/download')
  async download(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) conversationId: string,
    @Param('fileId') fileId: string,
    @Res({ passthrough: false }) res: Response,
  ): Promise<void> {
    await this.conversationsService.getOwned(conversationId, user.sub);
    const { stream, contentType, contentDisposition } = await this.filesService.downloadFile(fileId);
    res.setHeader('Content-Type', contentType);
    if (contentDisposition) res.setHeader('Content-Disposition', contentDisposition);
    stream.pipe(res);
  }
}
