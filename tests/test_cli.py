"""The ``pitwall-mcp`` command: transport choice and settings errors."""

from typing import Any

import pytest

from pitwall_mcp import __main__ as cli


class RecordingServer:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def run(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append((args, kwargs))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> RecordingServer:
    recording = RecordingServer()
    monkeypatch.setattr(cli, "create_server", lambda settings: recording)
    monkeypatch.setattr(cli, "bootstrap", lambda settings_class: None)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://reader@db/pitwall")
    return recording


def test_stdio_is_the_default(server: RecordingServer) -> None:
    assert cli.main([]) == 0
    assert server.calls == [(("stdio",), {})]


def test_http_serves_on_the_configured_host_and_port(
    server: RecordingServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOST", "0.0.0.0")  # noqa: S104 - what the container sets
    monkeypatch.setenv("PORT", "9000")

    assert cli.main(["--http"]) == 0
    assert server.calls == [(("streamable-http",), {"host": "0.0.0.0", "port": 9000})]  # noqa: S104


def test_invalid_settings_exit_with_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PORT", "not-a-port")

    assert cli.main([]) == 2
    assert "PORT" in capsys.readouterr().err.upper()
