# pitwall-mcp

[![CI](https://github.com/Dawoodikram482/pitwall-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Dawoodikram482/pitwall-mcp/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/pitwall-f1-mcp)](https://pypi.org/project/pitwall-f1-mcp/)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![mypy strict](https://img.shields.io/badge/mypy-strict-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

The MCP server of [Pit Wall](https://github.com/Dawoodikram482/agent-avenger), an AI race
strategist for Formula 1. It gives MCP clients (Claude Desktop, MCP Inspector and the Pit Wall
agent) typed, read-only tools over the session data that
[pitwall-ingest](https://github.com/Dawoodikram482/pitwall-ingest) loads into Postgres.

## Status

| Story | What | State |
| --- | --- | --- |
| PW-11 | Data tools: sessions, results, stints, gap history, driver comparison | Done (0.1.0) |
| PW-12 | Resources, the race debrief prompt and argument completion | Done (0.2.0) |
| PW-13 | Published to PyPI (`pitwall-f1-mcp`) and GHCR | Done (0.3.0) |

## Tools

All tools are read-only (`readOnlyHint`), return typed JSON (an output schema per tool) and take
drivers as a number (`"44"`) or a three-letter code (`"HAM"`, any case).

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_sessions` | `year`, `event` (name, country or circuit), `session_name`, `limit` (max 50) | Sessions newest first, with `session_key`, and whether the list was cut |
| `get_results` | `session_key` | Classification with grid, gap to the winner and status; safety car and VSC periods |
| `get_stints` | `session_key`, optional `driver` | Tyre stints (compound, laps, tyre age) and pit stops per driver |
| `gap_history` | `session_key`, `driver`, optional `reference_driver`, `from_lap`, `to_lap` | Per lap: position, gap to the leader or the reference, lap time, compound, pit and safety car flags (at most `MAX_LAPS_PER_CALL` laps) |
| `compare_drivers` | `session_key`, `drivers` (2 to 4) | Grid and finish, best lap, median clean-lap pace, stops, pit lane time, strategy |

A clean lap excludes lap 1, pit in and out laps and safety car or VSC laps, so the median is
real race pace. Errors come back as tool errors the model can act on, for example
"There is no session 999 in the database. Use list_sessions to find session keys." or
"No driver 'XYZ' in session 11388. Drivers in this session: NOR (1), VER (3), …".

## Resources

Markdown pages to read before calling tools, or to attach to a chat in Claude Desktop.

| URI | Content |
| --- | --- |
| `pitwall://coverage` | Seasons and sessions in the database by load status; the latest race with data |
| `pitwall://seasons/{year}` | The calendar: round, weekend, circuit, race session key, winner |
| `pitwall://sessions/{session_key}` | Classification with grid, gap, stops and tyre strategy per driver; safety cars, fastest lap, weather |
| `pitwall://circuits/{circuit}` | A circuit (`interlagos`, `spa`, `Brazil`): every race there, safety cars, median pit lane time |

## Prompt: `race_debrief`

| Argument | Example |
| --- | --- |
| `race` (required) | `Singapore 2026`, `Sao Paulo 2026` or a session key such as `11388` |
| `driver` (optional) | `HAM` or `44`: adds a section on that driver's race |

The prompt embeds the race's session page and asks the model to gather stints, gap histories
and comparisons with the tools, then write a headline, the result, how the race unfolded,
strategy verdicts and pace, using only numbers from tool results.

Arguments complete as you type: circuits, seasons and race session keys for the resources;
race names and, once a race is chosen, its drivers for the prompt.

## Install

| From | Command |
| --- | --- |
| PyPI | `pip install pitwall-f1-mcp`, or run it without installing: `uvx --from pitwall-f1-mcp pitwall-mcp` |
| Docker (GHCR) | `docker pull ghcr.io/dawoodikram482/pitwall-mcp:latest` |
| Source | Clone this repository and follow the Quickstart |

On PyPI the package is **pitwall-f1-mcp** (the name pitwall-mcp belongs to an unrelated
project); the command is `pitwall-mcp` and the import name `pitwall_mcp`. Every way needs a
database filled by [pitwall-ingest](https://github.com/Dawoodikram482/pitwall-ingest) and
its URL in `DATABASE_URL`.

## Quickstart

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and a database filled
by [pitwall-ingest](https://github.com/Dawoodikram482/pitwall-ingest).

```bash
uv sync                       # create .venv with all dependencies
cp .env.example .env          # then set DATABASE_URL (read-only role, see below)
uv run poe check              # lint, type check and tests (tests need Docker running)
uv run pitwall-mcp            # stdio, for Claude Desktop and MCP Inspector
uv run pitwall-mcp --http     # streamable HTTP on http://127.0.0.1:8000/mcp
```

### Read-only database role

Give the server its own login that can only read. The server already runs every query in a
read-only transaction with a statement timeout; the role is the second lock.

Create it **with SQL**, in your database's SQL editor (in Neon: SQL Editor, on the database
pitwall-ingest uses), using [`sql/read_only_role.sql`](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/sql/read_only_role.sql). Do not
create it in Neon's dashboard: Neon makes dashboard roles members of `neon_superuser`, which
can write to every table. The script ends with a check that must show `can_read = true`
and `can_delete = false`. Then use the role in `DATABASE_URL`.

### Claude Desktop

Add the server to `claude_desktop_config.json` (Settings → Developer → Edit Config), then
quit Claude Desktop from the tray icon and start it again. Use the **full path** of `uv` or
`uvx` (PowerShell: `(Get-Command uv).Source`, with `/` instead of `\`): Claude Desktop does
not always see the same `PATH` as your terminal.

From a clone of this repository (the URL stays in the clone's `.env`):

```json
{
  "mcpServers": {
    "pitwall": {
      "command": "C:/Users/you/.local/bin/uv.exe",
      "args": ["run", "--directory", "C:/path/to/pitwall-mcp", "pitwall-mcp"]
    }
  }
}
```

From PyPI, without a clone (the URL goes in the config, so use the read-only role):

```json
{
  "mcpServers": {
    "pitwall": {
      "command": "C:/Users/you/.local/bin/uvx.exe",
      "args": ["--from", "pitwall-f1-mcp", "pitwall-mcp"],
      "env": { "DATABASE_URL": "postgresql+psycopg://pitwall_reader:...@.../...?sslmode=require" }
    }
  }
}
```

Then ask, for example: "Why did Hamilton lose places in the 2026 Singapore Grand Prix?"

The debrief prompt and the resources are in the chat box's attach (**+**) menu, under
pitwall: pick `race_debrief`, type the race (it completes as you type) and send. A circuit
or session page is attached the same way.

### MCP Inspector

```bash
uv run poe inspect            # needs Node.js; opens the Inspector in the browser
```

### Docker

The image serves streamable HTTP on port 8000 at `/mcp`, with `/health` for health checks.
Each release is pushed to GitHub Container Registry as `<version>`, `<major>.<minor>` and
`latest`.

```bash
docker run --rm -p 8000:8000 --env-file .env ghcr.io/dawoodikram482/pitwall-mcp:latest

# or build it yourself
docker build -t pitwall-mcp .
docker run --rm -p 8000:8000 --env-file .env pitwall-mcp
```

## Releases

Bump `version` in `pyproject.toml` and add a matching section to `CHANGELOG.md` in the same
pull request. Merging it tags `v<version>`, publishes the release notes, builds and verifies
the package (also done on every pull request), publishes it to PyPI with trusted publishing
(no token stored) and pushes the Docker image to GHCR. See
[ADR 5](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0005-publish-to-pypi-and-ghcr.md).

## Tasks

Run `uv run poe` to list them.

| Task | What it does |
| --- | --- |
| `uv run poe check` | Everything CI runs: lint, type check, tests |
| `uv run poe lint` | ruff lint and format check |
| `uv run poe format` | Fix lint issues and format the code |
| `uv run poe typecheck` | mypy --strict on `src`, `tests` and `scripts` |
| `uv run poe test` | pytest with coverage |
| `uv run poe run` | Serve streamable HTTP |
| `uv run poe inspect` | Open MCP Inspector on the stdio server |
| `uv run poe hooks` | Install the pre-commit hooks |

## Tests

The tools are tested through a real MCP client (`mcp.Client`, in process) against a real
Postgres, loaded from `tests/fixtures/pitwall.sql`: the 2026 calendar plus full data for the
Singapore and São Paulo Grands Prix. Testcontainers starts that Postgres, so Docker must be
running; without Docker the database tests are skipped and the coverage gate fails. To use
your own throwaway database instead, set `TEST_DATABASE_URL` (the tests wipe it). Windows CI
runners have no Linux containers, so they run `pytest -m "not postgres"`.

## Project layout

```text
src/pitwall_mcp/
├── server.py           The MCP server: tools, instructions, lifespan, /health
├── catalog.py          Resources, the race_debrief prompt and argument completion
├── services/f1_data.py Read-only queries behind the tools and resources (SQLAlchemy Core)
├── services/markdown.py Markdown pages for the resources
├── domain/             Output models (with descriptions for the model) and errors
├── config.py           Settings (extends agent-core's)
└── __main__.py         Command line: pitwall-mcp [--http]
sql/                    The read-only role
tests/                  MCP client tests on a fixture database
docs/adr/               Architecture decision records
```

## Configuration

Copy `.env.example` to `.env` and adjust. `.env` is git-ignored.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | local `pitwall` | Postgres URL, ideally the read-only role |
| `MAX_LAPS_PER_CALL` | `100` | Most laps `gap_history` returns per call (1 to 200) |
| `STATEMENT_TIMEOUT_MS` | `5000` | Longest a query may run |
| `HOST` | `127.0.0.1` (Docker: `0.0.0.0`) | Address the HTTP transport binds to |
| `PORT` | `8000` | Port of the HTTP transport |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`, `console` | Logging from agent-core, always on standard error |

## Design decisions

- [ADR 1: Record architecture decisions](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0001-record-architecture-decisions.md)
- [ADR 2: Use poethepoet as the task runner](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0002-poethepoet-task-runner.md)
- [ADR 3: A small set of typed, read-only MCP tools](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0003-typed-read-only-mcp-tools.md)
- [ADR 4: Markdown resources and a prompt that embeds them](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0004-markdown-resources-and-debrief-prompt.md)
- [ADR 5: Publish to PyPI and GHCR](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0005-publish-to-pypi-and-ghcr.md)

## License

[MIT](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/LICENSE)
