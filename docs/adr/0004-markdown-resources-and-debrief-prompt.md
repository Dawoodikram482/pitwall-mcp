# 4. Markdown resources and a prompt that embeds them

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

Tools (ADR 3) answer one question each and return JSON. Two things were missing:

- **Context to start from.** A person in Claude Desktop wants to attach "the Singapore race"
  or "Interlagos" to a chat; a model benefits from an overview before choosing tools.
- **A repeatable task.** The post-race debrief is Pit Wall's main output (PW-19 automates
  it). Its quality depends on gathering the right data and keeping numbers grounded, which
  should not depend on how a user happens to phrase the request.

MCP has a primitive for each: resources (data the client reads or attaches) and prompts
(templates the user picks from a menu).

## Decision

- **Resources are short Markdown pages**, not JSON: they are read by people as often as by
  models, and tables are compact in a context window. Four of them: coverage (static), and
  templates for a season, a session and a circuit. Each page ends with where to go next.
- **Templates take friendly arguments.** Circuits accept a slug, a name, a location or a
  country (exact slug first, so "spa" is Spa-Francorchamps, not Spain); ambiguous or unknown
  input returns an error listing the options.
- **`race_debrief` embeds the session page** as an embedded resource and adds instructions:
  which tools to call, the sections to write, and the rule that every number comes from a
  tool result. It accepts "Singapore 2026" (accents optional) or a session key, plus an
  optional focus driver.
- **Argument completion** for every template argument and both prompt arguments; the driver
  list follows the race already chosen.
- **Same errors everywhere.** Data problems become `INVALID_PARAMS` errors with the same
  actionable text as the tools; database failures the same "not reachable" message.
- Static resources and completions get no request context in the SDK, so the lifespan
  publishes the data service in a small `DataSource` holder that all of them use.

## Alternatives considered

- **JSON resources:** consistent with the tools, but hard to read when attached in Claude
  Desktop, and longer in tokens.
- **A `debrief` tool that writes the debrief itself:** would call an LLM inside the MCP server,
  mixing data access with generation; the agent (PW-17) is where generation belongs.
- **A static resource per race and circuit:** hundreds of entries in the resource list;
  templates with completion scale with the data.

## Consequences

- The debrief prompt is the specification PW-19's automatic debrief will reuse.
- Markdown is a presentation contract: tests assert on the rendered rows, so a format change
  shows up as a test change in review.
