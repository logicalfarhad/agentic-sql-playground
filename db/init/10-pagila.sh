#!/bin/bash
# Create the `pagila` database and load the sample schema + data.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -c "CREATE DATABASE pagila;"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pagila -q -f /pagila/pagila-schema.sql
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname pagila -q -f /pagila/pagila-data.sql
echo "Pagila loaded."
