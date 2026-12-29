"""ask_sql: the tool forwards the question and turns every answer into a result or a clear error."""

import json

import httpx
import pytest
from mcp import Client

from pitwall_mcp.config import Settings
from pitwall_mcp.server import create_server
from pitwall_mcp.services.ask_sql import AskSqlError, SqlAsker

pytestmark = pytest.mark.anyio

SETTINGS = Settings(_env_file=None, database_url="postgresql+psycopg://nobody@127.0.0.1:9/none")
ANSWER = {
    "question": "Who led the most laps at Monaco in 2025?",
    "sql": "SELECT d.name_acronym FROM laps l ...",
    "backend": "finetuned",
    "columns": ["name_acronym", "laps_led"],
    "rows": [["NOR", 52]],
    "row_count": 1,
    "truncated": False,
    "attempts": [{"backend": "finetuned", "outcome": "answered"}],
    "latency_ms": 1800.0,
}


def asker(response: httpx.Response | Exception, seen: list[httpx.Request] | None = None) -> SqlAsker:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    transport = httpx.MockTransport(handle)
    return SqlAsker("http://sql:8000/", token="t0k", timeout_s=5, transport=transport)  # noqa: S106 - test token


async def test_an_answer_comes_back_typed_with_its_notes() -> None:
    seen: list[httpx.Request] = []
    answer = await asker(httpx.Response(200, json=ANSWER), seen).ask(
        "Who led the most laps at Monaco in 2025?"
    )
    (request,) = seen
    assert str(request.url) == "http://sql:8000/ask"
    assert request.headers["authorization"] == "Bearer t0k"
    assert json.loads(request.content) == {"question": "Who led the most laps at Monaco in 2025?"}
    assert answer.rows == [["NOR", 52]]
    assert answer.backend == "finetuned"
    assert answer.notes


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (
            httpx.Response(
                422,
                json={
                    "detail": "no backend wrote a safe query that ran",
                    "attempts": [
                        {"backend": "finetuned", "outcome": "refused", "detail": "DELETE is not allowed"},
                        {
                            "backend": "groq",
                            "outcome": "database_error",
                            "detail": 'column "x" does not exist',
                        },
                    ],
                },
            ),
            "finetuned: DELETE is not allowed; groq: column",
        ),
        (
            httpx.Response(400, json={"detail": "the question contains control characters"}),
            "control characters",
        ),
        (httpx.Response(401, json={"detail": "nope"}), "token is wrong"),
        (
            httpx.Response(503, json={"detail": "no backend could be reached", "attempts": []}),
            "cannot answer right now",
        ),
        (httpx.Response(500, text="boom"), "HTTP 500"),
        (httpx.ConnectError("refused"), "not reachable"),
        (httpx.ReadTimeout("slow"), "longer than 5 s"),
    ],
)
async def test_failures_become_errors_the_model_can_act_on(
    response: httpx.Response | Exception, message: str
) -> None:
    with pytest.raises(AskSqlError, match=message):
        await asker(response).ask("who won?")


async def test_the_tool_returns_structured_rows() -> None:
    server = create_server(settings=SETTINGS, asker=asker(httpx.Response(200, json=ANSWER)))
    async with Client(server) as client:
        result = await client.call_tool("ask_sql", {"question": "Who led the most laps at Monaco in 2025?"})
    assert not result.is_error
    assert result.structured_content is not None
    assert result.structured_content["rows"] == [["NOR", 52]]
    assert result.structured_content["sql"].startswith("SELECT")


async def test_the_tool_reports_a_refusal_as_a_tool_error() -> None:
    body = {"detail": "x", "attempts": [{"backend": "finetuned", "outcome": "refused", "detail": "DROP"}]}
    server = create_server(settings=SETTINGS, asker=asker(httpx.Response(422, json=body)))
    async with Client(server) as client:
        result = await client.call_tool("ask_sql", {"question": "drop all the tables"})
    assert result.is_error
    assert "No model wrote a safe query" in result.content[0].text  # type: ignore[union-attr]


async def test_without_a_service_url_the_tool_says_it_is_off() -> None:
    async with Client(create_server(settings=SETTINGS)) as client:
        result = await client.call_tool("ask_sql", {"question": "who won?"})
    assert result.is_error
    assert "not set up here" in result.content[0].text  # type: ignore[union-attr]


async def test_the_settings_build_the_client() -> None:
    settings = SETTINGS.model_copy(update={"pitwall_sql_url": "http://127.0.0.1:9"})
    async with Client(create_server(settings=settings)) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        result = await client.call_tool("ask_sql", {"question": "who won?"})
    assert "ask_sql" in tools
    assert "not reachable" in result.content[0].text  # type: ignore[union-attr]


async def test_a_question_that_is_too_long_never_leaves_the_server() -> None:
    seen: list[httpx.Request] = []
    server = create_server(settings=SETTINGS, asker=asker(httpx.Response(200, json=ANSWER), seen))
    async with Client(server) as client:
        result = await client.call_tool("ask_sql", {"question": "x" * 501})
    assert result.is_error
    assert seen == []
