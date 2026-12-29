/** Row shape of the `knowledge_repositories` table (see
 *  shared/CONTRACTS.md "Knowledge repositories"). `pipeline_config` here is
 *  the already-deserialized application-level shape (RepositoriesService
 *  parses the raw NVARCHAR(MAX) JSON text before returning it, same
 *  convention as MessageEntity.citations/attachments). */
export interface RepositoryEntity {
  id: string;
  name: string;
  description: string | null;
  created_by: string;
  pipeline_config: Record<string, unknown>;
  created_at: Date;
}

/** Row shape of a `repository_access` grant. */
export interface RepositoryAccessEntity {
  repository_id: string;
  user_id: string;
  granted_at: Date;
}
