#!/bin/sh
set -eu

# This script runs only when the PostgreSQL data volume is created. Changing
# credentials later requires explicit role changes; restarting is not enough.

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname postgres \
  --set=stock_db="$STOCK_DB_NAME" \
  --set=stock_owner="$STOCK_DB_OWNER" \
  --set=stock_owner_password="$STOCK_DB_OWNER_PASSWORD" \
  --set=stock_ingest="$STOCK_DB_INGEST_USER" \
  --set=stock_ingest_password="$STOCK_DB_INGEST_PASSWORD" \
  --set=stock_reader="$STOCK_DB_READER_USER" \
  --set=stock_reader_password="$STOCK_DB_READER_PASSWORD" \
  --set=n8n_db="$N8N_DB_NAME" \
  --set=n8n_user="$N8N_DB_USER" \
  --set=n8n_password="$N8N_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'stock_owner', :'stock_owner_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'stock_owner') \gexec

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'stock_ingest', :'stock_ingest_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'stock_ingest') \gexec

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'stock_reader', :'stock_reader_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'stock_reader') \gexec

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'n8n_user', :'n8n_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'n8n_user') \gexec

SELECT format('CREATE DATABASE %I OWNER %I', :'stock_db', :'stock_owner')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'stock_db') \gexec

SELECT format('CREATE DATABASE %I OWNER %I', :'n8n_db', :'n8n_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'n8n_db') \gexec

SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'stock_db') \gexec
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'n8n_db') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'stock_db', :'stock_owner') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'stock_db', :'stock_ingest') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'stock_db', :'stock_reader') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'n8n_db', :'n8n_user') \gexec
SQL

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$STOCK_DB_NAME" \
  --set=stock_owner="$STOCK_DB_OWNER" \
  --set=stock_ingest="$STOCK_DB_INGEST_USER" \
  --set=stock_reader="$STOCK_DB_READER_USER" <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SELECT format('ALTER SCHEMA public OWNER TO %I', :'stock_owner') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'stock_ingest') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'stock_reader') \gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO %I',
  :'stock_owner', :'stock_ingest'
) \gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I',
  :'stock_owner', :'stock_ingest'
) \gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT ON TABLES TO %I',
  :'stock_owner', :'stock_reader'
) \gexec
SQL
