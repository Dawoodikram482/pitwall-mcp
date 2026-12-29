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
| PW-14 | Strategy model: tyre degradation and pit loss fitted from data, backtested | Done (0.4.0) |
| PW-15 | MCP tools `pit_loss` and `simulate_strategy` on top of the model | Done (0.5.0) |
| PW-16 | Evaluation set: 40 strategy questions from real races | Next |
| PW-26 | `ask_sql`: free-form questions through pitwall-sql's text-to-SQL service | Done (0.7.0) |

## Tools

All tools are read-only (`readOnlyHint`), return typed JSON (an output schema per tool) and take
drivers as a number (`"44"`) or a three-letter code (`"HAM"`, any case).

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_sessions` | `year`, `event` (name, country or circuit), `session_name`, `limit` (max 50) | Sessions newest first, with `session_key`, and whether the list was cut |
| `get_results` | `session_key` | Classification with grid, gap to the winner and status; safety car and VSC periods |
| `get_stints` | `session_key`, optional `driver` | Tyre stints (compound, laps, tyre age) and pit stops per driver |
| `gap_history` | `session_key`, `driver`, optional `reference_driver`, `from_lap`, `to_lap` | Per lap: position, gap to the leader or the reference, lap time, compound, pit and safety car flags (at most `MAX_LAPS_PER_CALL` laps) |
| `compare_drivers` | `session_key`, `drivers` (2 to 4) | Grid and finish, best lap, median clean-lap pace, stops, pit lane time, strategy; each later driver's gaps to the first (`versus_first`) |
| `pit_loss` | `session_key` | What a stop cost under green, VSC and SC: the race's own medians, the values the simulator uses (with their sources), the circuit's history and the measured stops |
| `simulate_strategy` | `session_key`, `driver`, `stints` (1 to 5, each `compound`, `laps`, optional `tyre_age_at_start`) | The plan against the driver's real strategy: time difference, a one-line verdict, estimated finishing position, the model parameters used and where they came from, and notes to repeat |
| `ask_sql` | `question` (plain words, 3 to 500 characters) | For what the other tools do not cover: the rows, the SQL that produced them, which model wrote it (`finetuned` or `groq`), whether rows were cut, and notes to repeat |

`ask_sql` forwards the question to [pitwall-sql](https://github.com/Dawoodikram482/pitwall-sql)'s
`POST /ask` (`PITWALL_SQL_URL`), where a model writes one query: the fine-tuned 1.5B model in
llama.cpp first, gpt-oss-120b on Groq as the fallback. The query is checked (one SELECT on the
Pit Wall tables, no system functions) and run read-only with a timeout and a row cap, as a
login that cannot write. This server never runs generated SQL itself; without
`PITWALL_SQL_URL` the tool answers that it is not set up. How the service works:
[pitwall-sql docs/serving.md](https://github.com/Dawoodikram482/pitwall-sql/blob/main/docs/serving.md).

A clean lap excludes lap 1, pit in and out laps and safety car or VSC laps, so the median is
real race pace. `simulate_strategy` runs the deterministic strategy model (below), never the
language model, and its `notes` say what the result assumes. For example, Leclerc's one-stop in
Singapore 2026 (`[{"compound": "SOFT", "laps": 28}, {"compound": "MEDIUM", "laps": 34}]`):
"The plan is 1.7 s slower than what LEC really did, which would still have finished P2." Errors come back as tool errors the model can act on, for example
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

## Strategy model

What-if questions ("would a one-stop have won?") are answered by a deterministic model, never
by the language model: the model calculates, the LLM explains. It lives in
`pitwall_mcp.strategy`, is fitted per race from real laps, and is exposed through the
`pit_loss` and `simulate_strategy` tools.

**Lap time** on a clean green-flag lap is
`pace[driver] + offset[compound] + degradation[compound] × tyre age + fuel × lap`,
fitted with robust least squares (outliers trimmed). A compound is estimated from the race
only with at least 3 stints and 40 clean laps; otherwise it comes from the same circuit in
other seasons, then from priors shipped with the package. Wet races are not modelled.

**Pit loss** is measured from the race's own stops: under green flag from the driver's
neighbouring laps, under VSC or safety car from the growth of the gap to the leader against
cars that did not stop. A tyre change under red flag costs nothing.

**Simulation** replays a driver's race on any stint plan: modelled green laps, real lap 1,
real neutralised laps (or the nearest car's, if the driver pitted there in reality), and the
measured pit loss per stop. Comparing two plans for the same driver cancels most model bias.

**Backtest** ([full report](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/backtest.md), 2026 season):

| Check | Result |
| --- | --- |
| Lap time error on 887 held-out stints | 0.59 s per lap (baseline without a tyre model: 1.37 s) |
| Stints where the model beats the baseline | 813 of 887 |
| Race time error replaying 219 real strategies | median 4.5 s (0.08% of race time) |

Regenerate it with `uv run poe backtest`; the assumptions and their limits are in
[ADR 6](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0006-deterministic-strategy-model.md).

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

Create it **with SQL**, in your database's SQL editor using [`sql/read_only_role.sql`](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/sql/read_only_role.sql). The script ends with a check that must show `can_read = true`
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
| `uv run poe backtest` | Backtest the strategy model and rewrite `docs/backtest.md` |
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
├── services/strategy.py The strategy model as a service: cached fits, priors, pit losses
├── strategy/           Lap-time model, pit loss, simulator and backtest (numpy)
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
| `PITWALL_SQL_URL` | empty (tool off) | pitwall-sql's service for `ask_sql`, e.g. `http://127.0.0.1:8090` (compose: `http://sql:8000`) |
| `PITWALL_SQL_TOKEN` | empty | Its `ASK_API_TOKEN`, when it has one |
| `ASK_SQL_TIMEOUT_S` | `90` | Longest `ask_sql` waits (a CPU model and a fallback) |
| `HOST` | `127.0.0.1` (Docker: `0.0.0.0`) | Address the HTTP transport binds to |
| `PORT` | `8000` | Port of the HTTP transport |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`, `console` | Logging from agent-core, always on standard error |

## Design decisions

- [ADR 1: Record architecture decisions](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0001-record-architecture-decisions.md)
- [ADR 2: Use poethepoet as the task runner](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0002-poethepoet-task-runner.md)
- [ADR 3: A small set of typed, read-only MCP tools](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0003-typed-read-only-mcp-tools.md)
- [ADR 4: Markdown resources and a prompt that embeds them](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0004-markdown-resources-and-debrief-prompt.md)
- [ADR 5: Publish to PyPI and GHCR](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0005-publish-to-pypi-and-ghcr.md)
- [ADR 6: A deterministic strategy model, fitted per race](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/docs/adr/0006-deterministic-strategy-model.md)

## License

[MIT](https://github.com/Dawoodikram482/pitwall-mcp/blob/main/LICENSE)
