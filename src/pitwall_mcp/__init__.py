"""Pit Wall MCP: typed, read-only Formula 1 data tools, resources and prompts for AI clients."""

from importlib.metadata import PackageNotFoundError, version

DISTRIBUTION = "pitwall-f1-mcp"
"""The name on PyPI (``pip install pitwall-f1-mcp``); the import name is ``pitwall_mcp``."""

try:
    __version__ = version(DISTRIBUTION)
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled checkout
    __version__ = "0.0.0"

__all__ = ["DISTRIBUTION", "__version__"]
