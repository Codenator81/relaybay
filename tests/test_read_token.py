"""The read-only token: a second token for other agents that reaches only the MCP endpoints and
runs only the read allow-list of roles.py there, decided per HTTP request. The full token keeps
everything it had. No answer, log line or health field carries a token value.

Token values never reach a test's arguments or an assertion's operands: they travel inside
`Stand`, whose repr shows fingerprints, so a failure report prints no token either."""

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from starlette.testclient import TestClient

from relaybay.app import create_app
from relaybay.config import load_settings
from relaybay.mcp_server import roles
from relaybay.mcp_server.server import build_mcp, request_access
from relaybay.security import (
    ACCESS_KEY,
    FULL,
    READ,
    READ_TOKEN_NO_CLOSE,
    READ_TOKEN_REFUSED,
    load_or_create_token,
    rotate_token,
    token_id,
)
from relaybay.service import Service
from tests.conftest import BASE, LiveServer

ENDPOINTS = ("/mcp", "/mcp/agent", "/mcp/coordinator", "/mcp/reader")
REFUSED = "this connection uses the read-only token"
DESKTOP = "local_00000000-0000-0000-0000-0000000000b1"


@dataclass
class Stand:
    """Both tokens of one server (`live` for a running one, `client` for a TestClient)."""

    full: str
    read: str
    live: LiveServer | None = None
    client: TestClient | None = None

    def __repr__(self) -> str:
        return f"Stand(full={token_id(self.full)}, read={token_id(self.read)})"

    @property
    def url(self) -> str:
        assert self.live is not None
        return self.live.url

    @property
    def db(self) -> Path:
        assert self.live is not None
        return self.live.settings.db_path

    def bearer(self, full: bool) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.full if full else self.read}"}

    def clean(self, text: str) -> bool:
        """True when `text` carries neither token."""
        return self.full not in text and self.read not in text


def connect(stand: Stand, path: str, full: bool, mode: str = "legacy") -> Client:
    http = httpx2.AsyncClient(headers=stand.bearer(full), timeout=httpx2.Timeout(30, read=60))
    return Client(streamable_http_client(f"{stand.url}{path}", http_client=http), mode=mode)


def text_of(result: Any) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)


def snapshot(db: Path) -> str:
    """Every row of the database: equal before and after means nothing was written."""
    with sqlite3.connect(db) as conn:
        return "\n".join(conn.iterdump())


def last_event(db: Path) -> int:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT coalesce(max(id), 0) FROM event").fetchone()[0]


@pytest.fixture
def stand(live_server: Callable[[], LiveServer], tmp_path: Path) -> Stand:
    """A live server started with a read-only token issued before it."""
    read = rotate_token(tmp_path / "read-token")
    live = live_server()
    return Stand(full=live.token, read=read, live=live)


async def seed(stand: Stand) -> None:
    async with connect(stand, "/mcp", full=True) as client:
        for tool, args in (
            ("project_upsert", {"slug": "acme-shop"}),
            ("task_create", {"project": "acme-shop", "title": "Checkout", "session": "planner"}),
            (
                "plan_set",
                {
                    "task": "acme-shop-1",
                    "steps": [{"title": "Cart"}, {"title": "Pay"}],
                    "session": "planner",
                },
            ),
            (
                "decision_add",
                {"project": "acme-shop", "task": "acme-shop-1", "text": "Card", "session": "x"},
            ),
            ("comment_add", {"task": "acme-shop-1", "body": "Looks fine", "session": "x"}),
            ("backlog_add", {"project": "acme-shop", "title": "Retry", "session": "x"}),
            (
                "doc_update",
                {
                    "project": "acme-shop",
                    "doc": "spec",
                    "body": "# Spec\n\n## Checkout\n\nCard only.\n",
                    "reason": "first",
                    "base_version": 0,
                    "session": "x",
                },
            ),
        ):
            result = await client.call_tool(tool, args)
            assert not result.is_error, (tool, text_of(result))


# --- the lists --------------------------------------------------------------------------------


async def test_every_allowed_tool_reads_or_has_its_writing_arguments_dropped(
    tmp_path: Path,
) -> None:
    """A tool joins the allow-list only as a READ-annotated tool, or with the arguments through
    which it writes named in READ_TOKEN_STRIPPED: widening it is a deliberate edit here."""
    tools = {t.name: t for t in await build_mcp(Service(tmp_path / "a.sqlite")).list_tools()}
    assert roles.READ_TOKEN_TOOLS == roles.READER_TOOLS
    assert set(tools) >= roles.READ_TOKEN_TOOLS
    for name in roles.READ_TOKEN_TOOLS:
        annotations = tools[name].annotations
        read = annotations is not None and annotations.read_only_hint is True
        assert read or name in roles.READ_TOKEN_STRIPPED, name
    for name, arguments in roles.READ_TOKEN_STRIPPED.items():
        assert name in roles.READ_TOKEN_TOOLS
        assert set(arguments) <= set(tools[name].input_schema["properties"]), name
    # READ-annotated but it counts reads: outside the list on purpose.
    assert "memory_get" not in roles.READ_TOKEN_TOOLS


async def test_the_resource_and_prompt_lists_are_the_registered_ones(tmp_path: Path) -> None:
    """A new resource or prompt fails here until it is put on (or left off) the lists."""
    mcp = build_mcp(Service(tmp_path / "r.sqlite"))
    registered = {str(r.uri) for r in await mcp.list_resources()} | {
        t.uri_template for t in await mcp.list_resource_templates()
    }
    assert registered == roles.READ_TOKEN_RESOURCES
    assert {p.name for p in await mcp.list_prompts()} == roles.READ_TOKEN_PROMPTS


def test_access_is_decided_per_request_and_fails_closed() -> None:
    def context(request: object) -> SimpleNamespace:
        return SimpleNamespace(request_context=SimpleNamespace(request=request))

    assert request_access(None) == FULL  # in-process call
    assert request_access(context(None)) == FULL
    assert request_access(context(SimpleNamespace(scope={ACCESS_KEY: FULL}))) == FULL
    assert request_access(context(SimpleNamespace(scope={ACCESS_KEY: READ}))) == READ
    assert request_access(context(SimpleNamespace(scope={}))) == READ  # no mark: read
    assert request_access(context(SimpleNamespace(scope={ACCESS_KEY: "other"}))) == READ


def test_the_answers_name_the_tool_and_never_read_as_a_secret() -> None:
    """No "token: <word>": the board's secret filter would refuse a report quoting them."""
    from relaybay.domain.environments import find_secrets

    text = roles.read_token_refusal("tool", "task_update")
    assert "task_update" in text and "full token" in text and text.endswith("Nothing changed.")
    for answer in (text, READ_TOKEN_REFUSED, READ_TOKEN_NO_CLOSE, roles.READ_TOKEN_STRIPPED_NOTE):
        assert "token:" not in answer.lower() and find_secrets(answer) == [], answer


# --- MCP with the read-only token -------------------------------------------------------------


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_every_tool_outside_the_list_is_refused_on_every_endpoint(
    stand: Stand, tmp_path: Path, mode: str
) -> None:
    await seed(stand)
    everything = {t.name for t in await build_mcp(Service(tmp_path / "t.sqlite")).list_tools()}
    outside = sorted(everything - roles.READ_TOKEN_TOOLS)
    assert outside
    before = last_event(stand.db)
    for path in ENDPOINTS:
        async with connect(stand, path, full=False, mode=mode) as client:
            for name in outside:
                answer = await client.call_tool(name, {})
                message = text_of(answer)
                clean = stand.clean(message)
                assert answer.is_error, (path, name)
                assert REFUSED in message and name in message, (path, name)
                assert "Nothing changed." in message and "full token" in message
                assert clean, (path, name, "a token value in the answer")
            # Valid arguments change nothing either: refused before the tool runs.
            update = {"task": "acme-shop-1", "next_step": "Ship it", "session": "x"}
            answer = await client.call_tool("task_update", update)
            assert answer.is_error and REFUSED in text_of(answer)
            unknown = await client.call_tool("no_such_tool", {})
            assert unknown.is_error and REFUSED in text_of(unknown)
    assert last_event(stand.db) == before
    async with connect(stand, "/mcp", full=True) as client:
        assert "Ship it" not in text_of(await client.call_tool("task_get", {"task": "acme-shop-1"}))


@pytest.mark.parametrize("path", ENDPOINTS)
async def test_every_allowed_tool_runs_with_the_read_token(stand: Stand, path: str) -> None:
    await seed(stand)
    calls = {
        "task_context": {"task": "acme-shop-1"},
        "task_get": {"task": "acme-shop-1"},
        "plan_get": {"task": "acme-shop-1"},
        "review_get": {"task": "acme-shop-1"},
        "attachment_get": {"id": 1},
        "comments_list": {"task": "acme-shop-1"},
        "decision_list": {"project": "acme-shop", "task": "acme-shop-1"},
        "rules_get": {},
        "backlog_list": {"project": "acme-shop"},
        "doc_list": {"project": "acme-shop"},
        "doc_outline": {"project": "acme-shop", "doc": "spec"},
        "doc_get": {"project": "acme-shop", "doc": "spec", "section": "Checkout"},
        "doc_search": {"project": "acme-shop", "query": "card"},
    }
    assert set(calls) == roles.READ_TOKEN_TOOLS
    async with connect(stand, path, full=False) as client:
        for name, args in calls.items():
            answer = await client.call_tool(name, args)
            message = text_of(answer)
            assert REFUSED not in message, (path, name)
            # No attachment was seeded: a domain answer, not a refusal.
            assert not answer.is_error or name == "attachment_get", (name, message)
        assert "Checkout" in text_of(await client.call_tool("task_get", calls["task_get"]))
        assert "Card only." in text_of(await client.call_tool("doc_get", calls["doc_get"]))


async def test_task_context_with_the_read_token_saves_nothing(stand: Stand) -> None:
    await seed(stand)
    identity = {"session": DESKTOP, "session_title": "Reviewer", "hook_session": "cc-reader-1"}
    before, events = snapshot(stand.db), last_event(stand.db)
    async with connect(stand, "/mcp/reader", full=False) as client:
        answer = await client.call_tool("task_context", {"task": "acme-shop-1", **identity})
    assert not answer.is_error
    message = text_of(answer)
    assert "Checkout" in message and message.endswith(roles.READ_TOKEN_STRIPPED_NOTE)
    assert last_event(stand.db) == events
    assert snapshot(stand.db) == before  # no session row, hook link or read position
    # Without the arguments there is nothing to note.
    async with connect(stand, "/mcp/reader", full=False) as client:
        plain = text_of(await client.call_tool("task_context", {"task": "acme-shop-1"}))
    assert roles.READ_TOKEN_STRIPPED_NOTE not in plain
    # The same call with the full token does save the reader: the check above can see it.
    async with connect(stand, "/mcp/reader", full=True) as client:
        full = await client.call_tool("task_context", {"task": "acme-shop-1", **identity})
    assert not full.is_error and roles.READ_TOKEN_STRIPPED_NOTE not in text_of(full)
    with sqlite3.connect(stand.db) as conn:
        query = "SELECT count(*) FROM session WHERE external_id = ?"
        assert conn.execute(query, (DESKTOP,)).fetchone()[0] == 1
    assert snapshot(stand.db) != before


async def test_task_context_with_the_read_token_on_a_changed_file_document_saves_no_reader(
    stand: Stand, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A linked file document changed on disk may still be recorded (as by the document reads);
    nothing of the caller is saved, and the note says only that."""
    await seed(stand)
    handbook = tmp_path_factory.mktemp("repo") / "handbook.md"
    handbook.write_text("# Handbook\n\n## Rules\n\nCard only.\n", encoding="utf-8")
    async with connect(stand, "/mcp", full=True) as client:
        for tool, args in (
            (
                "doc_update",
                {
                    "project": "acme-shop",
                    "doc": "handbook",
                    "body": "-",
                    "reason": "add",
                    "base_version": 0,
                    "source_path": str(handbook),
                    "session": "planner",
                },
            ),
            ("task_doc_link", {"task": "acme-shop-1", "doc": "handbook", "section": "rules"}),
        ):
            answer = await client.call_tool(tool, args)
            assert not answer.is_error, (tool, text_of(answer))
    handbook.write_text("# Handbook\n\n## Rules\n\nCard or cash.\n", encoding="utf-8")
    identity = {"session": DESKTOP, "session_title": "Reviewer", "hook_session": "cc-reader-1"}
    counts = "SELECT (SELECT count(*) FROM session), (SELECT count(*) FROM reader_cursor)"
    with sqlite3.connect(stand.db) as conn:
        before = conn.execute(counts).fetchone()
    events = last_event(stand.db)
    async with connect(stand, "/mcp/reader", full=False) as client:
        answer = await client.call_tool("task_context", {"task": "acme-shop-1", **identity})
    assert not answer.is_error
    message = text_of(answer)
    assert message.endswith(roles.READ_TOKEN_STRIPPED_NOTE)
    assert "nothing was saved" not in message
    with sqlite3.connect(stand.db) as conn:
        assert conn.execute(counts).fetchone() == before
        kinds = conn.execute("SELECT DISTINCT kind FROM event WHERE id > ?", (events,)).fetchall()
    assert kinds == [
        ("document.updated",)
    ]  # the file's own change, as the document reads record it


async def test_resources_and_prompts_read_with_the_read_token(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(stand)
    async with connect(stand, "/mcp/reader", full=False) as client:
        for uri in (
            "relaybay://rules",
            "relaybay://rules/acme-shop",
            "relaybay://project/acme-shop",
            "relaybay://doc/acme-shop/spec",
            "relaybay://schema/task",
            "relaybay://contract",
        ):
            contents = (await client.read_resource(uri)).contents
            assert contents and getattr(contents[0], "text", ""), uri
        prompt = await client.get_prompt("start_task", {"project": "acme-shop", "task": ""})
        assert prompt.messages
        # A resource or prompt left off the lists is refused with the same answer.
        monkeypatch.setattr(roles, "READ_TOKEN_RESOURCES", frozenset())
        monkeypatch.setattr(roles, "READ_TOKEN_PROMPTS", frozenset())
        with pytest.raises(MCPError) as refused:
            await client.read_resource("relaybay://project/acme-shop")
        message = str(refused.value)
        clean = stand.clean(message)
        assert REFUSED in message and clean
        with pytest.raises(MCPError) as refused:
            await client.get_prompt("finish_stage", {"project": "acme-shop", "task": ""})
        assert REFUSED in str(refused.value) and "finish_stage" in str(refused.value)
    # The full token is not held to the lists.
    async with connect(stand, "/mcp", full=True) as client:
        assert (await client.read_resource("relaybay://project/acme-shop")).contents


def _rpc(stand: Stand, full: bool, session: str | None, body: dict[str, Any]) -> httpx2.Response:
    headers = {
        **stand.bearer(full),
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if session is not None:
        headers["mcp-session-id"] = session
        headers["mcp-protocol-version"] = "2025-06-18"
    return httpx2.post(f"{stand.url}/mcp", headers=headers, json=body, timeout=30)


def _message(response: httpx2.Response) -> dict[str, Any]:
    """The JSON-RPC message of a response, sent as JSON or as one SSE event."""
    if response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    data = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
    return json.loads([d for d in data if d][-1])


async def test_a_full_token_session_does_not_lend_its_access_to_a_read_request(
    stand: Stand,
) -> None:
    """The access level goes with each HTTP request, not with the MCP session it names."""
    await seed(stand)
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "probe", "version": "1"},
        },
    }
    opened = _rpc(stand, True, None, init)
    assert opened.status_code == 200
    session = opened.headers["mcp-session-id"]
    notified = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert _rpc(stand, True, session, notified).status_code in (200, 202)
    events = last_event(stand.db)
    write = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "task_update",
            "arguments": {"task": "acme-shop-1", "next_step": "Borrowed", "session": "x"},
        },
    }
    answer = _rpc(stand, False, session, write)
    assert answer.status_code == 200
    result = _message(answer)["result"]
    assert result["isError"] is True and REFUSED in result["content"][0]["text"]
    assert last_event(stand.db) == events
    # The same session with the full token still writes.
    write["id"] = 3
    done = _message(_rpc(stand, True, session, write))["result"]
    assert done.get("isError") is not True
    assert last_event(stand.db) > events
    # The read token cannot end the session (the SDK closes any session it is named).
    headers = {**stand.bearer(False), "mcp-session-id": session}
    headers["mcp-protocol-version"] = "2025-06-18"
    closed = httpx2.delete(f"{stand.url}/mcp/reader", headers=headers, timeout=30)
    assert (closed.status_code, closed.text) == (403, READ_TOKEN_NO_CLOSE)
    write["id"] = 4
    still = _rpc(stand, True, session, write)
    assert still.status_code == 200 and _message(still)["result"].get("isError") is not True
    # The full token still closes it.
    headers.update(stand.bearer(True))
    assert httpx2.delete(f"{stand.url}/mcp", headers=headers, timeout=30).status_code == 200


async def test_the_full_token_is_unchanged(stand: Stand) -> None:
    await seed(stand)
    async with connect(stand, "/mcp/reader", full=True) as client:
        # A tool the reader does not list still runs with the full token, a write too.
        update = {"task": "acme-shop-1", "next_step": "Ship it", "session": "x"}
        assert not (await client.call_tool("task_update", update)).is_error
        task = text_of(await client.call_tool("task_get", {"task": "acme-shop-1"}))
    assert "Ship it" in task


async def test_no_token_value_reaches_answers_logs_or_health(
    stand: Stand, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    await seed(stand)
    seen: list[str] = []
    async with connect(stand, "/mcp/agent", full=False) as client:
        for name, args in (
            ("task_update", {"task": "acme-shop-1", "next_step": "x"}),
            ("task_context", {"task": "acme-shop-1", "session": "x"}),
            ("task_get", {"task": "acme-shop-1"}),
        ):
            seen.append(text_of(await client.call_tool(name, args)))
    health = httpx2.get(f"{stand.url}/healthz", timeout=10)
    seen.append(health.text)
    ids_match = (health.json()["read_token_id"], health.json()["token_id"]) == (
        token_id(stand.read),
        token_id(stand.full),
    )
    assert ids_match
    seen.append(caplog.text)
    leaked = [i for i, text in enumerate(seen) if not stand.clean(text)]
    assert leaked == []


# --- outside MCP ------------------------------------------------------------------------------


@pytest.fixture
def board_stand(tmp_path: Path) -> Iterator[Stand]:
    settings = load_settings(home=tmp_path, environ={})
    full = load_or_create_token(settings.token_path)
    read = rotate_token(settings.read_token_path)
    with TestClient(create_app(settings), base_url=BASE) as client:
        yield Stand(full=full, read=read, client=client)


def test_hooks_and_api_refuse_the_read_token(board_stand: Stand) -> None:
    client = board_stand.client
    assert client is not None
    for method, path in (
        ("POST", "/hooks/claude-code"),
        ("POST", "/hooks/claude-code/wait"),
        ("GET", "/api/notifications"),
        ("POST", "/mcpx"),
    ):
        answer = client.request(method, path, headers=board_stand.bearer(False), json={})
        status, text = answer.status_code, answer.text
        assert (status, text) == (403, READ_TOKEN_REFUSED), path
    status = client.get("/api/notifications", headers=board_stand.bearer(True)).status_code
    assert status == 200
    nope = client.post("/mcp", json={}, headers={"Authorization": "Bearer nope"}).status_code
    assert nope == 401


def test_board_files_and_login_do_not_take_the_read_token(board_stand: Stand) -> None:
    client = board_stand.client
    assert client is not None
    headers = {**board_stand.bearer(False), "Accept": "text/html"}
    page = client.get("/", headers=headers, follow_redirects=False)
    status, location = page.status_code, page.headers.get("location", "")
    assert status == 303 and location.startswith("/login")
    status = client.get("/files/1", headers=board_stand.bearer(False)).status_code
    assert status == 401
    login = client.get(f"/login?token={board_stand.read}", follow_redirects=False)
    signed_in = [name for name in login.cookies if name.startswith("relaybay_session")]
    assert signed_in == []
    after = client.get("/", headers={"Accept": "text/html"}, follow_redirects=False).status_code
    assert after == 303
    same = client.get("/healthz").json()["read_token_id"] == token_id(board_stand.read)
    assert same


def test_no_read_token_file_means_none(client: TestClient, settings: Any) -> None:
    assert not settings.read_token_path.exists()  # serving never creates it
    assert client.get("/healthz").json()["read_token_id"] is None


def test_a_read_token_equal_to_the_full_one_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = load_settings(home=tmp_path, environ={})
    full = load_or_create_token(settings.token_path)
    settings.read_token_path.write_text(full + "\n", encoding="utf-8")
    stand = Stand(full=full, read=full)
    with caplog.at_level(logging.WARNING, logger="relaybay"):
        app = create_app(settings)
    clean = stand.clean(caplog.text)
    assert "holds the full token" in caplog.text and clean
    with TestClient(app, base_url=BASE) as client:
        assert client.get("/healthz").json()["read_token_id"] is None
        # Still the full token everywhere.
        status = client.get("/api/notifications", headers=stand.bearer(True)).status_code
        assert status == 200
