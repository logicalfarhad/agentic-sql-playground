#!/bin/bash
# Least-privilege roles.
#   agent_ro  - what the agent's SQL tool logs in as: SELECT only, read-only transactions,
#               statement timeout. The database enforces safety, not the prompt.
#   agent_app - owns the `agent` database (LangGraph checkpoints + long-term memory, Phase 2).
set -euo pipefail

: "${AGENT_RO_PASSWORD:?AGENT_RO_PASSWORD must be set}"
: "${AGENT_APP_PASSWORD:?AGENT_APP_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pagila \
  -v ro_pw="$AGENT_RO_PASSWORD" -v app_pw="$AGENT_APP_PASSWORD" <<'SQL'
CREATE ROLE agent_ro LOGIN PASSWORD :'ro_pw';
GRANT CONNECT ON DATABASE pagila TO agent_ro;
GRANT USAGE ON SCHEMA public TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO agent_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO agent_ro;
-- Column-level privacy: the agent must never see staff credentials.
REVOKE SELECT ON staff FROM agent_ro;
GRANT SELECT (staff_id, first_name, last_name, address_id, email, store_id, active,
              username, last_update) ON staff TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '15s';
ALTER ROLE agent_ro SET idle_in_transaction_session_timeout = '30s';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

CREATE ROLE agent_app LOGIN PASSWORD :'app_pw';
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -c "CREATE DATABASE agent OWNER agent_app;"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname agent \
  -c "CREATE EXTENSION IF NOT EXISTS vector;"
echo "Roles created."
