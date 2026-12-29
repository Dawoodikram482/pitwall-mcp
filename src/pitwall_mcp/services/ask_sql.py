"""``ask_sql``: free-form questions, answered by the pitwall-sql service (PW-26).

The fixed tools cover what a strategist usually needs; ``ask_sql`` is for everything else
("who led the most laps at Monaco this season?"). The question goes to pitwall-sql's
``POST /ask``, which has a model write one SQL query (the fine-tuned model on llama.cpp
first, Groq as the fallback), checks it, and runs it read-only with a timeout and a row
cap. This client only forwards the question and turns the service's answers and failures
into a typed result or a tool error the model can act on.

The MCP server never runs the generated SQL itself: the guard, the read-only login and the
model all live in one service, which is the one PW-25 measured.
"""

from __future__ import annotations

import httpx

from pitwall_mcp.domain.errors import F1DataError
from pitwall_mcp.domain.models import SqlAnswer

NOTES = [
    "This answer comes from a query a model wrote for the question; the query was checked and "
    "run read-only, and the rows are real data. If the rows do not fit the question, say so.",
]


class AskSqlError(F1DataError):
    """``ask_sql`` could not answer; the message says what to try instead."""


class SqlAsker:
    """The pitwall-sql service's ``POST /ask``."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str = "",
        timeout_s: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + "/ask"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._timeout = timeout_s
        self._transport = transport

    async def ask(self, question: str) -> SqlAnswer:
        """The rows that answer ``question``.

        Raises:
            AskSqlError: The service is down, refused the question, or found no safe query.
        """
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
                response = await http.post(self._url, json={"question": question}, headers=self._headers)
        except httpx.TimeoutException as error:
            message = (
                f"ask_sql took longer than {self._timeout:.0f} s; try a narrower question or the other tools."
            )
            raise AskSqlError(message) from error
        except httpx.TransportError as error:
            raise AskSqlError("ask_sql is not reachable right now; use the other tools instead.") from error
        if response.status_code == 200:
            body = response.json()
            return SqlAnswer(
                question=body["question"],
                sql=body["sql"],
                columns=body["columns"],
                rows=body["rows"],
                row_count=body["row_count"],
                truncated=body["truncated"],
                backend=body["backend"],
                notes=NOTES,
            )
        raise AskSqlError(_explain(response))


def _explain(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = {}
    detail = str(body.get("detail") or "") if isinstance(body, dict) else ""
    if response.status_code == 422 and isinstance(body, dict) and "attempts" in body:
        reasons = "; ".join(
            f"{a.get('backend')}: {a.get('detail') or a.get('outcome')}" for a in body.get("attempts", [])
        )
        return (
            f"No model wrote a safe query that answers this ({reasons}). Rephrase the question more "
            "concretely (season, event, driver code), or use the specific tools."
        )
    if response.status_code == 400:
        return f"The question was refused: {detail}. Ask it in plain words, under 500 characters."
    if response.status_code == 401:
        return "ask_sql is misconfigured (the token is wrong); use the specific tools instead."
    if response.status_code == 503:
        return f"ask_sql cannot answer right now ({detail}); use the specific tools instead."
    return f"ask_sql failed (HTTP {response.status_code}); use the specific tools instead."
