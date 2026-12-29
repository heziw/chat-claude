-- MSSQL schema for local dev / testing against a disposable container.
-- See /shared/CONTRACTS.md "Relational DB: Microsoft SQL Server" for the
-- authoritative schema + the Postgres->MSSQL conversion rules this follows.
-- Run against database `chatdb` (created by docker-entrypoint-initdb.d
-- tooling below, or manually: CREATE DATABASE chatdb;).

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'users')
CREATE TABLE users (
  id NVARCHAR(36) PRIMARY KEY,
  sso_subject NVARCHAR(255) UNIQUE NOT NULL,
  display_name NVARCHAR(255) NOT NULL,
  role NVARCHAR(50) NOT NULL DEFAULT 'user',
  created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
);

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'conversations')
CREATE TABLE conversations (
  id NVARCHAR(36) PRIMARY KEY,
  user_id NVARCHAR(36) NOT NULL REFERENCES users(id),
  title NVARCHAR(500) NOT NULL DEFAULT N'שיחה חדשה',
  retention_days INT NOT NULL DEFAULT 90,
  last_active_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
  status NVARCHAR(20) NOT NULL DEFAULT 'active',
  system_prompt NVARCHAR(MAX) NULL,
  created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
);

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'messages')
CREATE TABLE messages (
  id NVARCHAR(36) PRIMARY KEY,
  conversation_id NVARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role NVARCHAR(20) NOT NULL,
  content NVARCHAR(MAX) NOT NULL,
  citations NVARCHAR(MAX) NOT NULL DEFAULT '[]',
  attachments NVARCHAR(MAX) NOT NULL DEFAULT '[]',
  created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
);

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'file_metadata')
CREATE TABLE file_metadata (
  id NVARCHAR(36) PRIMARY KEY,
  conversation_id NVARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  original_name NVARCHAR(500) NOT NULL,
  file_type NVARCHAR(20) NOT NULL,
  nfs_path NVARCHAR(1000) NOT NULL,
  size_bytes BIGINT NOT NULL,
  index_status NVARCHAR(20) NOT NULL DEFAULT 'pending',
  milvus_partition NVARCHAR(100) NULL,
  structured_store_ref NVARCHAR(1000) NULL,
  error_message NVARCHAR(MAX) NULL,
  created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
);

-- Knowledge repositories: persistent, named document collections, independent
-- of any single conversation. See shared/CONTRACTS.md "Knowledge repositories"
-- for the full design (private-by-default access via repository_access,
-- repository_files mirrors file_metadata's shape on purpose -- see CONTRACTS.md
-- for why this is a sibling table rather than a polymorphic owner column).
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'knowledge_repositories')
CREATE TABLE knowledge_repositories (
  id NVARCHAR(36) PRIMARY KEY,
  name NVARCHAR(255) NOT NULL,
  description NVARCHAR(MAX) NULL,
  created_by NVARCHAR(36) NOT NULL REFERENCES users(id),
  pipeline_config NVARCHAR(MAX) NOT NULL DEFAULT '{}', -- JSON: {"post_steps": [...], ...}
  created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
);

-- Private-by-default sharing: a repository is visible/usable only by its
-- creator unless an explicit grant exists here.
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'repository_access')
CREATE TABLE repository_access (
  repository_id NVARCHAR(36) NOT NULL REFERENCES knowledge_repositories(id) ON DELETE CASCADE,
  user_id NVARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  granted_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
  PRIMARY KEY (repository_id, user_id)
);

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'repository_files')
CREATE TABLE repository_files (
  id NVARCHAR(36) PRIMARY KEY,
  repository_id NVARCHAR(36) NOT NULL REFERENCES knowledge_repositories(id) ON DELETE CASCADE,
  original_name NVARCHAR(500) NOT NULL,
  file_type NVARCHAR(20) NOT NULL,
  nfs_path NVARCHAR(1000) NOT NULL,
  size_bytes BIGINT NOT NULL,
  index_status NVARCHAR(20) NOT NULL DEFAULT 'pending',
  milvus_partition NVARCHAR(100) NULL,
  structured_store_ref NVARCHAR(1000) NULL,
  error_message NVARCHAR(MAX) NULL,
  summary NVARCHAR(MAX) NULL,
  translated_text NVARCHAR(MAX) NULL,
  created_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET()
);

-- A chat conversation may optionally draw additional retrieval context from
-- one or more repositories, on top of its own uploaded files.
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'conversation_repositories')
CREATE TABLE conversation_repositories (
  conversation_id NVARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  repository_id NVARCHAR(36) NOT NULL REFERENCES knowledge_repositories(id) ON DELETE CASCADE,
  PRIMARY KEY (conversation_id, repository_id)
);

-- Parent-document ("small-to-big") retrieval: chunk_id -> the larger
-- surrounding text to use for generation once that chunk is retrieved.
-- No FK on owner_id (it's either a conversation_id or a repository_id,
-- selected by owner_kind) -- same "no polymorphic column" reasoning as
-- repository_files above.
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'chunk_parent_text')
CREATE TABLE chunk_parent_text (
  chunk_id NVARCHAR(64) PRIMARY KEY,
  parent_text NVARCHAR(MAX) NOT NULL,
  owner_kind NVARCHAR(20) NOT NULL, -- 'conversation' | 'repository'
  owner_id NVARCHAR(36) NOT NULL
);

-- Migrations for columns added after the tables above first shipped --
-- guarded so this script stays idempotent against an already-running DB
-- (docker-entrypoint-initdb.d only runs CREATE DATABASE scripts once, but
-- this file is also re-run manually in dev after a schema change).
IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('conversations') AND name = 'system_prompt')
ALTER TABLE conversations ADD system_prompt NVARCHAR(MAX) NULL;

IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('messages') AND name = 'attachments')
ALTER TABLE messages ADD attachments NVARCHAR(MAX) NOT NULL DEFAULT '[]';

IF NOT EXISTS (SELECT 1 FROM users WHERE sso_subject = 'dev-user')
INSERT INTO users (id, sso_subject, display_name, role)
VALUES ('00000000-0000-4000-8000-000000000000', 'dev-user', 'Dev User', 'admin');
