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
import { CreateRepositoryDto } from './dto/create-repository.dto';
import { GrantAccessDto } from './dto/grant-access.dto';
import { RepositoryAccessEntity, RepositoryEntity } from './repository.entity';
import { RepositoriesService } from './repositories.service';

@Controller('repositories')
@UseGuards(JwtAuthGuard)
export class RepositoriesController {
  constructor(private readonly repositoriesService: RepositoriesService) {}

  @Get()
  async list(@CurrentUser() user: AuthenticatedUser): Promise<RepositoryEntity[]> {
    return this.repositoriesService.listForUser(user.sub);
  }

  @Post()
  async create(
    @CurrentUser() user: AuthenticatedUser,
    @Body() dto: CreateRepositoryDto,
  ): Promise<RepositoryEntity> {
    return this.repositoriesService.create(user.sub, dto.name, dto.description, dto.pipeline_config);
  }

  @Get(':id')
  async getOne(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) id: string,
  ): Promise<RepositoryEntity> {
    return this.repositoriesService.getAccessible(id, user.sub);
  }

  @Delete(':id')
  @HttpCode(204)
  async remove(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) id: string,
  ): Promise<void> {
    await this.repositoriesService.delete(id, user.sub);
  }

  @Post(':id/access')
  async grantAccess(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) id: string,
    @Body() dto: GrantAccessDto,
  ): Promise<{ granted: true }> {
    await this.repositoriesService.grantAccess(id, user.sub, dto.user_id);
    return { granted: true };
  }

  @Delete(':id/access/:userId')
  @HttpCode(204)
  async revokeAccess(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) id: string,
    @Param('userId', new ParseUUIDPipe()) userId: string,
  ): Promise<void> {
    await this.repositoriesService.revokeAccess(id, user.sub, userId);
  }

  @Get(':id/access')
  async listAccess(
    @CurrentUser() user: AuthenticatedUser,
    @Param('id', new ParseUUIDPipe()) id: string,
  ): Promise<RepositoryAccessEntity[]> {
    return this.repositoriesService.listAccess(id, user.sub);
  }
}
