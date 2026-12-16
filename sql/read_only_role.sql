-- A read-only Postgres role for pitwall-mcp.
--
-- The server already runs every query in a READ ONLY transaction with a statement timeout;
-- this role is the second lock: it may only SELECT, so even a bug cannot change data.
--
-- How to run it (once, as the database owner):
--   * Neon: SQL Editor, on the branch and database that pitwall-ingest uses.
--   * Create the role HERE, with SQL. Do not create it in Neon's dashboard: Neon makes
--     dashboard roles members of neon_superuser, which can write to every table, and the
--     owner cannot change such roles afterwards.
--   * Replace the password placeholder with a long random one (20+ letters and digits) and
--     never commit it. It goes only into pitwall-mcp's .env (or Claude Desktop's config):
--       DATABASE_URL=postgresql+psycopg://pitwall_reader:<password>@<host>/<database>?sslmode=require
--
-- Safe to run while pitwall-ingest is loading: it changes permissions, not data.
-- To start over: DROP OWNED BY pitwall_reader; DROP ROLE pitwall_reader;

CREATE ROLE pitwall_reader WITH LOGIN PASSWORD 'replace-with-a-long-random-password';

-- Works whatever the database is called (Neon's default is neondb).
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO pitwall_reader', current_database());
END
$$;

GRANT USAGE ON SCHEMA public TO pitwall_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pitwall_reader;

-- Tables that later migrations add become readable too. Default privileges belong to the
-- role that creates tables, so run this as the role that runs the migrations (the owner).
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO pitwall_reader;

-- Sessions of this role are read-only and short by default as well.
ALTER ROLE pitwall_reader SET default_transaction_read_only = on;
ALTER ROLE pitwall_reader SET statement_timeout = '10s';

-- Check: must return can_read = true, can_delete = false, and no admin groups.
SELECT has_table_privilege('pitwall_reader', 'laps', 'SELECT') AS can_read,
       has_table_privilege('pitwall_reader', 'laps', 'DELETE') AS can_delete,
       (SELECT string_agg(r.rolname, ', ')
        FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid
        WHERE m.member = 'pitwall_reader'::regrole) AS member_of;
