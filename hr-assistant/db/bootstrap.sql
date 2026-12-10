-- hr-assistant: provisioning of the assistant's own database, on its OWN PostgreSQL
-- (container assistant-db in hr-assistant/compose.yaml). Nothing here touches Horilla.
--
-- Runs automatically once, when the assistant-db volume is empty, through
-- /docker-entrypoint-initdb.d, as the instance admin (assistant_admin).
-- The app password comes from the environment variable AI_ASSISTANT_DB_PASSWORD
-- (compose passes ASSISTANT_DB_PASSWORD from .env), so it never appears in this file,
-- in a command line or in psql history. Safe to re-run: every step checks first.
--
-- Creates: role ai_assistant (login, not superuser), database ai_assistant_db owned by it.

\getenv ai_password AI_ASSISTANT_DB_PASSWORD
\if :{?ai_password}
\else
  \echo 'AI_ASSISTANT_DB_PASSWORD is not set; nothing was changed.'
  \quit
\endif

-- 1. Login role for FastAPI only: no superuser, cannot create databases or roles,
--    at most 10 connections.
SELECT 'CREATE ROLE ai_assistant LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 10'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ai_assistant')\gexec
ALTER ROLE ai_assistant WITH PASSWORD :'ai_password';
ALTER ROLE ai_assistant SET statement_timeout = '5s';
ALTER ROLE ai_assistant SET idle_in_transaction_session_timeout = '30s';

-- 2. The assistant's own database, owned by that role.
SELECT 'CREATE DATABASE ai_assistant_db OWNER ai_assistant'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'ai_assistant_db')\gexec
REVOKE ALL ON DATABASE ai_assistant_db FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE ai_assistant_db TO ai_assistant;

-- 3. Inside ai_assistant_db: the public schema belongs to the assistant role.
\connect ai_assistant_db
ALTER SCHEMA public OWNER TO ai_assistant;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
-- Vector search for policy documents; only the admin can add an extension.
CREATE EXTENSION IF NOT EXISTS vector;

\echo 'ai_assistant_db is ready. Next: alembic upgrade head (the migrate service does it).'
