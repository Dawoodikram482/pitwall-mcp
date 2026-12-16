# 5. Publish to PyPI and GHCR

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Release R1 (PW-13) makes Pit Wall's MCP server installable without cloning the repository:
`pip install` or `uvx` for Claude Desktop and other MCP clients, and a container image for
hosting (Cloud Run, PW-28). The name `pitwall-mcp` on PyPI already belongs to an unrelated
project, and PyPI refuses packages whose dependencies point at a Git URL, which is how
agent-core was installed until now.

## Decision

- Publish the package as **pitwall-f1-mcp**; keep the command `pitwall-mcp` and the import
  name `pitwall_mcp` (`[tool.uv.build-backend] module-name`).
- Depend on **agent-avenger-core** from PyPI (agent-core's ADR 7), so the metadata only
  names PyPI packages.
- Publish from the release workflow when a merge creates a new tag: the reusable
  `package.yml` builds the sdist and wheel, runs `twine check --strict`, installs the wheel
  into an empty environment and starts the command; then the files are attached to the
  GitHub release and uploaded with **trusted publishing** (no API token).
- Push the Docker image to **GitHub Container Registry** with the workflow's own token, tagged
  `<version>`, `<major>.<minor>` and `latest`, for linux/amd64 (what Cloud Run runs).
- Run `package.yml` on every pull request as well.

## Alternatives considered

- **A different name such as pitwall-mcp-server:** pitwall-f1-mcp says what it is about.
- **Docker Hub:** another account and token; GHCR sits next to the code and needs neither.
- **Multi-architecture images (arm64 too):** slower builds through emulation and nothing
  needs arm64 yet; easy to add later in `platforms`.

## Consequences

- Upgrading agent-core is a version bump in `pyproject.toml` and `uv lock`, like any library.
- PyPI versions are permanent; a bad release is fixed with a new version.
- The repository and the GHCR image are public, so the code is part of the portfolio.
- The first release needs a one-time pending publisher on pypi.org, and GHCR may need the
  package set to public once (see the PR).
