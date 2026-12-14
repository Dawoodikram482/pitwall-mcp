# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-15

### Added

- Resources as Markdown pages: `pitwall://coverage`, `pitwall://seasons/{year}`,
  `pitwall://sessions/{session_key}` and `pitwall://circuits/{circuit}`.
- The `race_debrief` prompt: takes a race ("Singapore 2026", accents optional, or a session
  key) and an optional driver, embeds the race page and asks for a debrief grounded in tool
  results.
- Argument completion for circuits, seasons, race session keys, race names and drivers.
- ADR 4.

### Changed

- The server instructions mention the resources and the prompt.
- Database failures read the same in tools, resources and prompts.

## [0.1.0] - 2026-12-15

### Added

- Project created from python-service-template: uv, ruff, mypy strict, pytest with an
  80% coverage gate, pre-commit hooks, Dockerfile and CI.
- MCP server (MCP Python SDK 2) over stdio (`pitwall-mcp`) and streamable HTTP
  (`pitwall-mcp --http`, at `/mcp`, with `/health`).
- Five read-only data tools with output schemas: `list_sessions`, `get_results`,
  `get_stints`, `gap_history` and `compare_drivers`.
- Every query runs in a read-only transaction with a statement timeout; `gap_history` returns
  at most `MAX_LAPS_PER_CALL` laps and says when it cut the range.
- Errors the model can act on: unknown sessions point to `list_sessions`, unknown drivers list
  the drivers in the session, a database outage is a short retryable message.
- `sql/read_only_role.sql` for a SELECT-only database role.
- Tests through a real MCP client against a Postgres fixture (Singapore and São Paulo 2026).
- ADR 3.

### Changed

- The Docker image serves streamable HTTP and installs agent-core from GitHub at build time.
- CI runs the database tests on Linux only; Windows runs the tests that need no database.

### Removed

- The template's HTTP API, health service and clock.

[Unreleased]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Dawoodikram482/pitwall-mcp/releases/tag/v0.1.0
