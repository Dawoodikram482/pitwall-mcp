# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.1] - 2026-12-31

### Added

- The release's Docker image is now built for linux/amd64 and linux/arm64 and pushed
  to GitHub Container Registry as `ghcr.io/dawoodikram482/pitwall-mcp:<version>`
  (also `<major>.<minor>` and `latest`), for the always-on stack on the Oracle Ampere VM
  (PW-28).

## [0.7.0] - 2026-12-29

### Added

- MCP tool `ask_sql` (PW-26): a free-form question in plain words, answered by pitwall-sql's
  `POST /ask` (one generated, checked, read-only SQL query; the fine-tuned model first, Groq
  as the fallback). Returns the rows, the SQL, which model wrote it, whether rows were cut
  and notes to repeat. The service's refusals, failures and outages come back as tool errors
  that say what to try instead; a question over 500 characters never leaves the server.
- Settings `PITWALL_SQL_URL` (empty: the tool says it is not set up), `PITWALL_SQL_TOKEN`
  and `ASK_SQL_TIMEOUT_S`.

### Changed

- The server instructions send questions the other tools do not cover to `ask_sql`, and
  ask for the specific tools first.

## [0.6.0] - 2026-12-18

### Added

- `compare_drivers` reports gaps (PW-35): every driver after the first has `versus_first`,
  its median clean lap, best lap, pit lane time, finish and grid places minus the first
  driver's (negative = quicker or ahead), and the result names `reference_driver`. A model
  comparing drivers can quote the gap instead of subtracting, which the strategist's
  grounding check rejects. The tool description says so.

## [0.5.0] - 2026-12-16

### Added

- MCP tool `pit_loss` (PW-15): what a stop cost under green, VSC and SC in a race, the values
  the simulator uses with the source of each condition, the circuit's history and the
  measured stops.
- MCP tool `simulate_strategy` (PW-15): a stint plan against the driver's real strategy, with
  the time difference, a one-line verdict, the estimated finishing position and gap, the
  model parameters used and their sources, and the model's notes.
- Typed tool inputs and outputs: `StintInput` (dry compounds only), `PitLossResult`,
  `StrategySimulation`.

### Changed

- The server instructions send "what if" questions to `simulate_strategy` and ask for its
  notes to be repeated.
- The `race_debrief` prompt checks key decisions with `pit_loss` and `simulate_strategy`.

## [0.4.0] - 2026-12-16

### Added

- Strategy model (PW-14) in `pitwall_mcp.strategy`:
  - a lap-time model per race (driver pace, compound offset and degradation, fuel effect)
    fitted with robust least squares, with priors from the same circuit and from the package
    where a race has too little of a compound;
  - pit loss per race and condition (green, VSC, SC) measured from real stops;
  - a deterministic simulator for any stint plan, and a comparison with the real strategy
    that estimates the finishing position;
  - a backtest (held-out stints, race replays, pit-loss stability) with a CLI and report.
- `Strategy` service with cached fits, the basis of PW-15's MCP tools.
- `uv run poe backtest`, `docs/backtest.md` and the shipped `strategy/priors.json`.
- numpy as a dependency.
- ADR 6.

### Changed

- The build backend accepts uv_build up to 0.13.

### Data handling

- Open-ended neutralisations in the timing data end where the field is back to racing pace.
- Laps where the whole field is more than 7% off pace (damp track, unflagged incidents) and
  red-flag laps are excluded from fitting.

## [0.3.0] - 2026-12-16

### Changed

- Published on PyPI as **pitwall-f1-mcp** (PW-13; the name pitwall-mcp was taken). The
  command stays `pitwall-mcp` and the import name `pitwall_mcp`.
- Depends on `agent-avenger-core>=0.4.0` from PyPI instead of agent-core v0.2.1 from a Git
  tag; the Docker build no longer needs git.
- `pitwall_mcp.__version__` reads the installed `pitwall-f1-mcp` version
  (`pitwall_mcp.DISTRIBUTION`); before, the renamed install would have reported 0.0.0.
- `sql/read_only_role.sql` works on Neon: create the role with SQL (dashboard roles can
  write), any database name, and a final check of the role's rights.
- README: install from PyPI or GHCR, Claude Desktop from PyPI with `uvx`, absolute links for
  PyPI's project page.

### Added

- Releases build and verify the package, attach it to the GitHub release, publish it to PyPI
  with trusted publishing and push the Docker image to `ghcr.io/<owner>/pitwall-mcp` as
  `<version>`, `<major>.<minor>` and `latest`.
- Every pull request builds the package and installs it into an empty environment.
- ADR 5.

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

[Unreleased]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Dawoodikram482/pitwall-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Dawoodikram482/pitwall-mcp/releases/tag/v0.1.0
