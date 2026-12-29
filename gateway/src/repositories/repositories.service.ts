import { ForbiddenException, Injectable, NotFoundException } from '@nestjs/common';
import { randomUUID } from 'crypto';
import { DatabaseService } from '../common/database/database.service';
import { IngestionClient } from '../common/http/ingestion.client';
import { RepositoryAccessEntity, RepositoryEntity } from './repository.entity';

/** Raw DB row shape before pipeline_config is parsed from JSON text. */
type RawRepositoryRow = Omit<RepositoryEntity, 'pipeline_config'> & { pipeline_config: string };

@Injectable()
export class RepositoriesService {
  constructor(
    private readonly db: DatabaseService,
    private readonly ingestionClient: IngestionClient,
  ) {}

  /** Repositories the user created, or was explicitly granted access to
   *  (private-by-default sharing -- see shared/CONTRACTS.md "Knowledge
   *  repositories"). */
  async listForUser(userId: string): Promise<RepositoryEntity[]> {
    const result = await this.db.query<RawRepositoryRow>(
      `SELECT r.* FROM knowledge_repositories r
       WHERE r.created_by = $1
          OR EXISTS (SELECT 1 FROM repository_access a WHERE a.repository_id = r.id AND a.user_id = $1)
       ORDER BY r.created_at DESC`,
      [userId],
    );
    return result.rows.map((row) => this.parseRow(row));
  }

  async create(
    userId: string,
    name: string,
    description: string | undefined,
    pipelineConfig: Record<string, unknown> | undefined,
  ): Promise<RepositoryEntity> {
    const result = await this.db.query<RawRepositoryRow>(
      `INSERT INTO knowledge_repositories (id, name, description, created_by, pipeline_config)
       OUTPUT INSERTED.*
       VALUES ($1, $2, $3, $4, $5)`,
      [randomUUID(), name, description ?? null, userId, JSON.stringify(pipelineConfig ?? {})],
    );
    return this.parseRow(result.rows[0]);
  }

  /** Fetches a repository and asserts `userId` is its creator OR has an
   *  explicit `repository_access` grant. Mirrors
   *  ConversationsService.getOwned's ownership-check pattern, but "owned or
   *  shared-with" instead of strictly "owned" -- used by every
   *  repository-scoped endpoint (ingest, query, linking, download). */
  async getAccessible(repositoryId: string, userId: string): Promise<RepositoryEntity> {
    const repo = await this.findById(repositoryId);
    if (repo.created_by === userId) {
      return repo;
    }
    const access = await this.db.query<RepositoryAccessEntity>(
      `SELECT 1 FROM repository_access WHERE repository_id = $1 AND user_id = $2`,
      [repositoryId, userId],
    );
    if (access.rows.length === 0) {
      throw new ForbiddenException('You do not have access to this repository');
    }
    return repo;
  }

  /** Stricter than getAccessible -- only the creator may grant/revoke
   *  access or delete the repository. */
  private async assertOwner(repositoryId: string, userId: string): Promise<void> {
    const repo = await this.findById(repositoryId);
    if (repo.created_by !== userId) {
      throw new ForbiddenException('Only the repository creator can do this');
    }
  }

  async grantAccess(repositoryId: string, granterUserId: string, granteeUserId: string): Promise<void> {
    await this.assertOwner(repositoryId, granterUserId);
    const existing = await this.db.query(
      `SELECT 1 FROM repository_access WHERE repository_id = $1 AND user_id = $2`,
      [repositoryId, granteeUserId],
    );
    if (existing.rows.length === 0) {
      await this.db.query(
        `INSERT INTO repository_access (repository_id, user_id) VALUES ($1, $2)`,
        [repositoryId, granteeUserId],
      );
    }
  }

  async revokeAccess(repositoryId: string, granterUserId: string, granteeUserId: string): Promise<void> {
    await this.assertOwner(repositoryId, granterUserId);
    await this.db.query(`DELETE FROM repository_access WHERE repository_id = $1 AND user_id = $2`, [
      repositoryId,
      granteeUserId,
    ]);
  }

  async listAccess(repositoryId: string, userId: string): Promise<RepositoryAccessEntity[]> {
    await this.assertOwner(repositoryId, userId);
    const result = await this.db.query<RepositoryAccessEntity>(
      `SELECT repository_id, user_id, granted_at FROM repository_access WHERE repository_id = $1`,
      [repositoryId],
    );
    return result.rows;
  }

  /** Links a repository to a conversation so queries in that conversation
   *  also reach into it (see M4). Caller must already have verified
   *  conversation ownership (ConversationsService.getOwned) -- this only
   *  checks that `userId` can access the repository being linked. Idempotent:
   *  linking an already-linked repository is a silent no-op. */
  async linkToConversation(conversationId: string, repositoryId: string, userId: string): Promise<void> {
    await this.getAccessible(repositoryId, userId);
    const existing = await this.db.query(
      `SELECT 1 FROM conversation_repositories WHERE conversation_id = $1 AND repository_id = $2`,
      [conversationId, repositoryId],
    );
    if (existing.rows.length === 0) {
      await this.db.query(
        `INSERT INTO conversation_repositories (conversation_id, repository_id) VALUES ($1, $2)`,
        [conversationId, repositoryId],
      );
    }
  }

  async unlinkFromConversation(conversationId: string, repositoryId: string): Promise<void> {
    await this.db.query(
      `DELETE FROM conversation_repositories WHERE conversation_id = $1 AND repository_id = $2`,
      [conversationId, repositoryId],
    );
  }

  /** Repositories linked to a conversation. Unlike listForUser, this
   *  doesn't re-check per-repository access -- a repository can only have
   *  been linked by someone who had access at link time (linkToConversation
   *  enforces that), and unsharing doesn't retroactively unlink. */
  async listForConversation(conversationId: string): Promise<RepositoryEntity[]> {
    const result = await this.db.query<RawRepositoryRow>(
      `SELECT r.* FROM knowledge_repositories r
       JOIN conversation_repositories cr ON cr.repository_id = r.id
       WHERE cr.conversation_id = $1
       ORDER BY r.created_at DESC`,
      [conversationId],
    );
    return result.rows.map((row) => this.parseRow(row));
  }

  async delete(repositoryId: string, userId: string): Promise<void> {
    await this.assertOwner(repositoryId, userId);
    // Clean up ingestion-service owned data (Milvus partition, NFS files)
    // first -- same "best-effort, don't block the DB delete on it" shape as
    // ConversationsService.delete's ingestionClient.deleteConversationFiles
    // call.
    await this.ingestionClient.deleteRepository(repositoryId);
    await this.db.query(`DELETE FROM knowledge_repositories WHERE id = $1`, [repositoryId]);
  }

  private async findById(repositoryId: string): Promise<RepositoryEntity> {
    const result = await this.db.query<RawRepositoryRow>(
      `SELECT * FROM knowledge_repositories WHERE id = $1`,
      [repositoryId],
    );
    const row = result.rows[0];
    if (!row) {
      throw new NotFoundException('Repository not found');
    }
    return this.parseRow(row);
  }

  private parseRow(row: RawRepositoryRow): RepositoryEntity {
    return { ...row, pipeline_config: this.parseConfig(row.pipeline_config) };
  }

  private parseConfig(value: unknown): Record<string, unknown> {
    if (typeof value !== 'string' || value.length === 0) {
      return {};
    }
    try {
      return JSON.parse(value);
    } catch {
      return {};
    }
  }
}
