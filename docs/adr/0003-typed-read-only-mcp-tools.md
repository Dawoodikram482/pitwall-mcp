# 3. A small set of typed, read-only MCP tools

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

The Pit Wall agent, Claude Desktop and any other MCP client reach the F1 data through this
server. A language model calls the tools, so their shape decides how well it reasons: too many
tools and it picks the wrong one; free-form SQL and it writes slow or wrong queries; huge
answers and it runs out of context. The database is a free Neon instance, so one runaway
query hurts everything else. Mistakes must come back as something the model can fix on its
next call, not as a stack trace.

## Decision

- **Five task-shaped tools**, not one per table and no SQL tool: `list_sessions`,
  `get_results`, `get_stints`, `gap_history`, `compare_drivers`. Each answers a question a race
  strategist asks; the joins (laps with stints, pit stops and race control) happen in the server.
- **Typed in and out.** Arguments carry descriptions and limits (Pydantic `Field`), and every
  tool returns a Pydantic model, so clients get an output schema and structured JSON.
- **Read-only twice.** Each call runs in `SET TRANSACTION READ ONLY` with a `statement_timeout`;
  in production the server also logs in as a SELECT-only role (`sql/read_only_role.sql`).
  Tools carry `readOnlyHint` so clients can call them without asking.
- **Bounded answers.** `list_sessions` returns at most 50 rows and `gap_history` at most
  `MAX_LAPS_PER_CALL` laps; both say when they cut the answer, so the model can ask for more.
- **Errors written for the model.** Domain errors become MCP tool errors (`is_error`) with the
  next step in the text ("Use list_sessions…", the list of drivers). Database failures become a
  short retryable message; details go to the log, never to the client.
- **Blocking queries off the event loop.** SQLAlchemy runs synchronously in a worker thread
  (`anyio.to_thread`), which keeps the code simple and the server responsive.
- **Two transports, one server.** stdio for Claude Desktop and MCP Inspector; streamable HTTP
  for Docker and Cloud Run (`pitwall-mcp --http`), with `/health` for health checks.

## Alternatives considered

- **A generic `run_sql` tool:** flexible, but the model would have to learn the schema, could
  write unbounded queries, and every answer would be untyped.
- **One tool per table:** simple to build, but pushes the joins onto the model, which costs
  calls and gets them wrong.
- **An async driver (asyncpg):** no thread hop, but the data layer of pitwall-ingest is
  synchronous SQLAlchemy and the load is a few calls per minute.

## Consequences

- New questions mean new tools or new fields, reviewed like any other API change.
- Tests exercise the tools through a real MCP client against a real Postgres, so the schemas,
  annotations and error texts the model sees are what is tested.
- The output models are also the contract for the Pit Wall agent (PW-14 onwards).
