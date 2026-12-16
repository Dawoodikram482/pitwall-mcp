"""The package reports the version it was installed with, under its PyPI name."""

import tomllib
from importlib.metadata import version
from pathlib import Path

import pitwall_mcp

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_version_is_the_installed_distribution_version() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]

    assert project["name"] == pitwall_mcp.DISTRIBUTION
    assert pitwall_mcp.__version__ == version(pitwall_mcp.DISTRIBUTION) == project["version"]
