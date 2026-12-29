// Mirrors the `knowledge_repositories` table from shared/CONTRACTS.md
// "Knowledge repositories".
export interface Repository {
  id: string;
  name: string;
  description: string | null;
  created_by: string;
  pipeline_config: Record<string, unknown>;
  created_at: string;
}

export interface CreateRepositoryRequest {
  name: string;
  description?: string;
  pipeline_config?: Record<string, unknown>;
}

export interface RepositoryAccessGrant {
  repository_id: string;
  user_id: string;
  granted_at: string;
}
