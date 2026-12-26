#!/bin/bash
# Create the `pagila` database and load the sample schema + data.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -c "CREATE DATABASE pagila;"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pagila -q -f /pagila/pagila-schema.sql
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pagila -q -f /pagila/pagila-data.sql
# Fuzzy text matching for the agent's value-linking tool (find_values).
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pagila \
  -c "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;"
echo "Pagila loaded."
