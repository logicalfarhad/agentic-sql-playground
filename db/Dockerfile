# Postgres 18 with pgvector (needed from Phase 2 for embeddings/memory),
# pre-loaded with the Pagila sample database on first start.
FROM pgvector/pgvector:pg18

# Pagila: DVD-rental sample DB (PostgreSQL licence) - https://github.com/devrimgunduz/pagila
ARG PAGILA_REF=master
ADD https://raw.githubusercontent.com/devrimgunduz/pagila/${PAGILA_REF}/pagila-schema.sql /pagila/pagila-schema.sql
ADD https://raw.githubusercontent.com/devrimgunduz/pagila/${PAGILA_REF}/pagila-data.sql /pagila/pagila-data.sql
RUN chmod 644 /pagila/*.sql

# Scripts run once, in name order, when the data volume is empty.
COPY init/ /docker-entrypoint-initdb.d/
