import {
  Body,
  Controller,
  Delete,
  Get,
  HttpCode,
  Param,
  ParseUUIDPipe,
  Post,
  UseGuards,
} from '@nestjs/common';
import { CurrentUser } from '../auth/current-user.decorator';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { AuthenticatedUser } from '../auth/jwt-payload.interface';
import { ConversationsService } from '../conversations/conversations.service';
import { LinkRepositoryDto } from './dto/link-repository.dto';
import { RepositoryEntity } from './repository.entity';
import { RepositoriesService } from './repositories.service';

/** Conversation <-> repository linking (M3). A conversation optionally
 *  draws retrieval from N repositories in addition to its own uploaded
 *  files (see M4) -- see CONTRACTS.md's "Knowledge repositories" section.
 */
@Controller('conversations/:id/repositories')
@UseGuards(JwtAuthGuard)
export class ConversationRepositoriesController {
  constructor(
    private readonly conversationsService: ConversationsService,
    private readonly repositoriesService: RepositoriesService,
  ) {}

  @Get()
  async list(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) conversationId: string,
  ): Promise<RepositoryEntity[]> {
    await this.conversationsService.getOwned(conversationId, user.sub);
    return this.repositoriesService.listForConversation(conversationId);
  }

  @Post()
  async link(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) conversationId: string,
    @Body() dto: LinkRepositoryDto,
  ): Promise<void> {
    await this.conversationsService.getOwned(conversationId, user.sub);
    await this.repositoriesService.linkToConversation(conversationId, dto.repository_id, user.sub);
  }

  @Delete(':repositoryId')
  @HttpCode(204)
  async unlink(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) conversationId: string,
    @Param('repositoryId', new ParseUUIDPipe()) repositoryId: string,
  ): Promise<void> {
    await this.conversationsService.getOwned(conversationId, user.sub);
    await this.repositoriesService.unlinkFromConversation(conversationId, repositoryId);
  }
}
