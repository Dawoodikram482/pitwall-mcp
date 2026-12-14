-- A read-only Postgres role for pitwall-mcp.
--
-- The server already runs every query in a READ ONLY transaction with a statement timeout;
-- this role is the second lock: even a bug cannot change data, because the role may only SELECT.
--
-- Run it once as the database owner (in Neon: SQL Editor, database "pitwall"). Pick your own
-- password where it says so, and never commit it. Then put the role in pitwall-mcp's .env:
--
--   DATABASE_URL=postgresql+psycopg://pitwall_reader:<password>@<host>/pitwall?sslmode=require
--
-- pitwall-ingest keeps using the owner role; only the MCP server uses this one.

CREATE ROLE pitwall_reader WITH LOGIN PASSWORD 'change-me';  -- replace before running

GRANT CONNECT ON DATABASE pitwall TO pitwall_reader;
GRANT USAGE ON SCHEMA public TO pitwall_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pitwall_reader;

-- Tables that later migrations add become readable too. Run this as the role that runs the
-- migrations (the owner), because default privileges belong to the role that creates tables.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO pitwall_reader;

-- Belt and braces: sessions of this role are read-only and short by default as well.
ALTER ROLE pitwall_reader SET default_transaction_read_only = on;
ALTER ROLE pitwall_reader SET statement_timeout = '10s';
