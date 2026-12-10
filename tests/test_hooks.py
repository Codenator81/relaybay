"""Hook receiver: status mapping, linking hook sessions, coalescing, SessionEnd, hook client."""

import asyncio
import io
import json
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from relaybay import hook_client, machine_setup
from relaybay.domain.hooks import folder_name, parse_hook
from relaybay.service import Service
from tests.conftest import run_in_app

FIXTURES = Path(__file__).parent / "fixtures" / "claude_code_hooks.json"
RECORDED: dict[str, dict[str, Any]] = json.loads(FIXTURES.read_text(encoding="utf-8"))
CWD = RECORDED["SessionStart"]["cwd"]
CC_A = RECORDED["SessionStart"]["session_id"]
CC_B = "2f9d7a10-5b3c-4e8a-a1d2-77c3e4f5a6b7"
DESKTOP_A = f"local_{uuid.UUID(int=1)}"
DESKTOP_B = f"local_{uuid.UUID(int=2)}"


def hook(event: str, cc_id: str = CC_A, **extra: Any) -> dict[str, Any]:
    return RECORDED[event] | {"session_id": cc_id} | extra


async def bound_task(service: Service, session: str = DESKTOP_A, title: str = "Checkout"):
    await service.upsert_project("acme-shop", repo_path=CWD)
    return await service.create_task("acme-shop", title, stage="dev", session=session)


def test_parse_hook_keeps_no_prompt_or_tool_input() -> None:
    parsed = {e: parse_hook(p) for e, p in RECORDED.items()}
    assert {e: (p.status, p.activity) for e, p in parsed.items() if p} == {
        "SessionStart": ("working", "started (startup)"),
        "UserPromptSubmit": ("working", "prompt"),
        "PreToolUse": ("working", "Bash"),
        "PostToolUse": ("working", "Bash"),
        "Notification": ("waiting", "Claude needs your permission to use Bash"),
        "Stop": ("idle", "turn finished"),
        "SessionEnd": ("ended", "session ended"),
    }
    assert parsed["SessionEnd"].end_reason == "prompt_input_exit"
    assert parse_hook({"hook_event_name": "Stop"}) is None  # no session id
    assert parse_hook(["not", "an", "object"]) is None
    assert folder_name("C:\\code\\acme-shop\\") == "acme-shop"
    assert folder_name("/home/dev/demo-api") == "demo-api"


async def test_status_follows_the_events_and_desktop_session_end_keeps_tasks(
    service: Service,
) -> None:
    task = await bound_task(service)
    for event, status in (
        ("SessionStart", "working"),
        ("Notification", "waiting"),
        ("Stop", "idle"),
        ("UserPromptSubmit", "working"),
        ("SessionEnd", "ended"),
    ):
        await service.record_hook(hook(event))
        current = await service.get_task(task.key)
        assert (current.session_external_id, current.session_status) == (DESKTOP_A, status)
    # A desktop session outlives its Claude Code process: the next SessionStart links the new one.
    assert (await service.task_detail(task.key)).bindings[0].unbound_at is None


async def test_session_end_unbinds_a_plain_session_unless_it_goes_on(service: Service) -> None:
    task = await bound_task(service, session="acme-shop")  # the folder name: hooks reuse it
    await service.record_hook(hook("SessionStart"))
    assert (await service.get_task(task.key)).session_status == "working"
    await service.record_hook(hook("SessionEnd", reason="clear"))  # /clear: same window goes on
    assert (await service.get_task(task.key)).session_name == "acme-shop"
    await service.record_hook(hook("SessionStart", CC_B, source="clear"))
    assert (await service.get_task(task.key)).session_status == "working"

    with service.bus.subscribe() as sub:
        await service.record_hook(hook("SessionEnd", CC_B))
        events = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
    after = await service.get_task(task.key)
    assert after.session_id is None
    unbound = [e for e in events if e.kind == "task.session_unbound"]
    assert unbound and unbound[0].payload["reason"] == "session_end"
    assert unbound[0].payload["end_reason"] == "prompt_input_exit"
    detail = await service.task_detail(task.key)
    assert detail.bindings[0].unbound_at is not None  # history kept


async def test_desktop_session_relinks_its_new_claude_code_id(service: Service) -> None:
    """/clear or a restart gives the desktop session a new Claude Code id: the SessionStart
    names the desktop session (from the hook's environment) and the link moves by itself."""
    await service.upsert_project("acme-shop", repo_path=CWD)
    task = await service.create_task(
        "acme-shop", "Checkout", stage="dev", session=DESKTOP_A, hook_session=CC_A
    )
    await service.record_hook(hook("SessionEnd", reason="clear"))
    linked = await service.record_hook(
        hook("SessionStart", CC_B, source="clear", relaybay_host_session=DESKTOP_A.upper())
    )
    assert linked is not None and linked.external_id == DESKTOP_A
    assert (linked.cc_session_id, linked.cc_exact) == (CC_B, True)
    assert (await service.get_task(task.key)).session_status == "working"
    await service.add_owner_comment(task.key, "Check the totals")
    answer = await service.hook_answer(hook("UserPromptSubmit", CC_B))
    assert answer is not None
    assert "Check the totals" in answer["hookSpecificOutput"]["additionalContext"]
    assert [s.name for s in await service.unlinked_hook_sessions()] == []


async def test_ended_desktop_session_is_not_guessed_and_late_end_is_dropped(
    service: Service,
) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    task = await service.create_task(
        "acme-shop", "Checkout", stage="dev", session=DESKTOP_A, hook_session=CC_A
    )
    await service.record_hook(hook("SessionEnd"))
    # A terminal `claude` in the same folder (no desktop id) is not guessed onto it ...
    terminal = await service.record_hook(hook("SessionStart", CC_B))
    assert terminal is not None and terminal.external_id is None
    assert (await service.get_task(task.key)).session_status == "ended"
    # ... so the reopened window links itself, even on a plain startup.
    reopened = "3c1e2d4f-0000-4000-8000-000000000003"
    linked = await service.record_hook(
        hook("SessionStart", reopened, relaybay_host_session=DESKTOP_A)
    )
    assert linked is not None and linked.external_id == DESKTOP_A
    # A SessionEnd for an id nobody holds (it arrived after the new id took over) adds nothing.
    before = await service.list_sessions()
    assert (
        await service.record_hook(hook("SessionEnd", "8b0c1f6e-0000-4000-8000-000000000004"))
        is None
    )
    assert len(await service.list_sessions()) == len(before)


async def test_host_session_never_takes_a_live_link(service: Service) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    task = await service.create_task(
        "acme-shop", "Checkout", stage="dev", session=DESKTOP_A, hook_session=CC_A
    )
    await service.record_hook(hook("SessionStart"))
    # A `claude` started from the desktop session's own tools inherits its id: a plain startup
    # does not move a link that is still live.
    nested = "3c1e2d4f-0000-4000-8000-000000000001"
    other = await service.record_hook(
        hook("SessionStart", nested, cwd="/tmp/elsewhere", relaybay_host_session=DESKTOP_A)
    )
    assert other is not None and other.external_id is None
    current = await service.get_task(task.key)
    assert (current.session_external_id, current.session_status) == (DESKTOP_A, "working")

    # Nor does the nested process's own compaction or a `claude -c -p` resume: it runs unattended.
    for source in ("compact", "resume"):
        await service.record_hook(
            hook("SessionStart", nested, source=source, relaybay_host_session=DESKTOP_A)
        )
    await service.add_owner_comment(task.key, "For the window only")
    assert await service.hook_answer(hook("PreToolUse", nested)) is None
    answer = await service.hook_answer(hook("PreToolUse"))
    assert answer is not None and "For the window only" in str(answer)
    # The window itself resuming after a restart (its old process sent no SessionEnd) moves it.
    restarted = "3c1e2d4f-0000-4000-8000-000000000002"
    moved = await service.record_hook(
        hook(
            "SessionStart",
            restarted,
            source="resume",
            relaybay_host_session=DESKTOP_A,
            relaybay_host_attended="1",
        )
    )
    assert moved is not None and (moved.external_id, moved.cc_session_id) == (DESKTOP_A, restarted)

    # An id another session's agent linked itself is never taken.
    await service.create_task("acme-shop", "Payment", session=DESKTOP_B, hook_session=CC_B)
    await service.record_hook(hook("SessionStart", CC_B))
    taken = await service.record_hook(
        hook(
            "SessionStart",
            CC_B,
            source="resume",
            relaybay_host_session=DESKTOP_A,
            relaybay_host_attended="1",
        )
    )
    assert taken is not None and taken.external_id == DESKTOP_B
    # Unknown or malformed desktop ids change nothing.
    for host in (DESKTOP_B.replace("2", "9"), "local_nope", 7):
        assert parse_hook(hook("SessionStart", relaybay_host_session=host)).host_session in (
            None,
            DESKTOP_B.replace("2", "9"),
        )


async def test_unknown_events_change_nothing(service: Service) -> None:
    await bound_task(service)
    before = await service.last_event_id()
    assert (
        await service.record_hook({"hook_event_name": "PostToolBatch", "session_id": CC_A}) is None
    )
    assert await service.record_hook({"hook_event_name": "Future", "session_id": CC_A}) is None
    assert await service.last_event_id() == before


async def test_exact_link_from_hook_session_wins_over_the_folder_guess(service: Service) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    # No desktop session is bound yet: the hook session becomes a plain one named after the folder.
    guessed = await service.record_hook(hook("SessionStart"))
    assert guessed is not None and guessed.name == "acme-shop" and guessed.external_id is None

    task = await service.create_task(
        "acme-shop", "Checkout", session=DESKTOP_A, session_title="Checkout", hook_session=CC_A
    )
    assert (task.session_name, task.session_status) == ("Checkout", "working")
    # The guessed row handed over its status and is gone; later events reach the desktop session.
    assert [s.name for s in await service.unlinked_hook_sessions()] == []
    await service.record_hook(hook("Notification"))
    assert (await service.get_task(task.key)).session_status == "waiting"


async def test_a_write_that_changes_nothing_still_links_the_hook_session(
    service: Service,
) -> None:
    """#275: an unchanged next_step (or an unchanged document) with hook_session links it."""
    await service.upsert_project("acme-shop", repo_path=CWD)
    task = await service.create_task("acme-shop", "Checkout", stage="dev", next_step="Pay")
    same = await service.update_task(
        task.key, {"next_step": "Pay"}, session=DESKTOP_A, hook_session=CC_A
    )
    assert same.version == task.version  # nothing written to the card
    [row] = [r.session for r in await service.list_sessions() if r.session.cc_session_id == CC_A]
    assert row.external_id == DESKTOP_A and row.cc_exact

    await service.update_document("acme-shop", "notes", "# Notes\nA.", "first", 0)
    await service.update_document(
        "acme-shop", "notes", "# Notes\nA.", "same", 1, session=DESKTOP_B, hook_session=CC_B
    )
    [row] = [r.session for r in await service.list_sessions() if r.session.cc_session_id == CC_B]
    assert row.external_id == DESKTOP_B and row.cc_exact


async def test_exact_link_through_an_alias_and_report_add(service: Service) -> None:
    from relaybay.service import collect_notes

    task = await bound_task(service)
    # task_bind_session never links a hook id (the caller may bind someone else) ...
    await service.bind_session(task.key, "checkout-dev")
    await service.record_hook(hook("Stop", CC_B))  # linked by the folder guess only
    [row] = [r.session for r in await service.list_sessions() if r.session.cc_session_id == CC_B]
    assert row.external_id == DESKTOP_A and not row.cc_exact
    # ... the agent's own write through its alias does.
    await service.add_report(task.key, "changed · S · a", session="checkout-dev", hook_session=CC_B)
    await service.record_hook(hook("Stop", CC_B))
    assert (await service.get_task(task.key)).session_status == "idle"

    # An id another live session linked itself is not moved; the write says so.
    other = await service.create_task("acme-shop", "Payment", stage="dev", session=DESKTOP_B)
    with collect_notes() as notes:
        await service.add_report(
            other.key, "changed · S · retry", session=DESKTOP_B, hook_session=CC_B
        )
    assert len(notes) == 1 and "belongs to another session" in notes[0]
    await service.record_hook(hook("PreToolUse", CC_B))
    assert (await service.get_task(task.key)).session_status == "working"
    assert (await service.get_task(other.key)).session_status is None

    # Once that session ended, the id may move.
    await service.record_hook(hook("SessionEnd", CC_B))
    await service.add_report(other.key, "changed · S · again", session=DESKTOP_B, hook_session=CC_B)
    await service.record_hook(hook("PreToolUse", CC_B))
    assert (await service.get_task(other.key)).session_status == "working"


async def test_a_new_name_with_the_own_hook_id_is_that_desktop_session(service: Service) -> None:
    """A launched session that does not know its local_ id writes with a readable name and its
    own hook id: the write is that desktop session's, with no warning (seen 2026-11-23)."""
    from relaybay.service import collect_notes

    task = await bound_task(service)
    await service.add_report(task.key, "inspected · S · a", session=DESKTOP_A, hook_session=CC_A)
    with collect_notes() as notes:
        await service.add_report(
            task.key, "inspected · S · b", session="checkout context test", hook_session=CC_A
        )
    assert len(notes) == 1 and "that session was used, not a new one named" in notes[0]
    assert "belongs to another session" not in notes[0]
    names = {s.session.name for s in await service.list_sessions()}
    assert "checkout context test" not in names
    from relaybay.db import repo as db

    first, second = await db.list_reports(service._r, task.id, 5)
    assert first.session_id == second.session_id is not None
    # The write names its caller, as it named itself, inside that session (#286).
    authors = {r.author for r in (first, second)}
    assert authors == {DESKTOP_A, f"checkout context test (in {DESKTOP_A})"}
    # A name the board already knows keeps its own row, and the warning stays.
    other = await service.create_task("acme-shop", "Payment", session="payment-dev")
    with collect_notes() as notes:
        await service.add_report(
            other.key, "inspected · S · c", session="payment-dev", hook_session=CC_A
        )
    assert len(notes) == 1 and "belongs to another session" in notes[0]


async def test_cwd_fallback_links_the_one_bound_desktop_session(service: Service) -> None:
    task = await bound_task(service)
    await service.record_hook(hook("SessionStart", cwd=CWD + "/src"))  # a subfolder counts
    assert (await service.get_task(task.key)).session_status == "working"


async def test_two_sessions_in_the_same_folder(service: Service) -> None:
    task = await bound_task(service)
    first = await service.record_hook(hook("SessionStart", CC_A))
    second = await service.record_hook(hook("SessionStart", CC_B))
    assert first is not None and first.external_id == DESKTOP_A
    # The only desktop session is taken by the first hook session: the second is not guessed.
    assert second is not None and second.external_id is None
    assert second.unlinked_reason and "linked to other hooks" in second.unlinked_reason
    await service.record_hook(hook("Stop", CC_B))
    assert (await service.get_task(task.key)).session_status == "working"
    assert [s.cc_session_id for s in await service.unlinked_hook_sessions()] == [CC_B]

    # The agent of the second session names itself: exact link, out of the unlinked list.
    await service.create_task("acme-shop", "Payment", session=DESKTOP_B, hook_session=CC_B)
    assert await service.unlinked_hook_sessions() == []


async def test_several_bound_desktop_sessions_stay_unlinked(service: Service) -> None:
    first = await bound_task(service)
    second = await service.create_task("acme-shop", "Payment", session=DESKTOP_B)
    session = await service.record_hook(hook("SessionStart"))
    assert session is not None and session.unlinked_reason is not None
    assert "2 desktop sessions in acme-shop could match" in session.unlinked_reason
    for task in (first, second):
        assert (await service.get_task(task.key)).session_status is None


async def test_folder_of_two_projects_is_ambiguous(service: Service) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    await service.upsert_project("demo-api", repo_path=CWD)
    session = await service.record_hook(hook("SessionStart"))
    assert session is not None
    assert session.unlinked_reason == "the folder belongs to several projects (acme-shop, demo-api)"


async def test_activity_is_coalesced_per_window(tmp_path: Path) -> None:
    # A window no runner outlasts: nothing is written by the clock while the test runs; the
    # window's end is then run by hand, so the result does not depend on timing.
    window = 60.0
    svc = Service(tmp_path / "db.sqlite", hook_activity_window=window)
    await svc.start()
    try:
        task = await bound_task(svc)
        await svc.record_hook(hook("SessionStart"))
        svc._status_evented.clear()  # as if the last stored event were a minute old
        with svc.bus.subscribe() as sub:
            for tool in ("Read", "Edit", "Bash"):
                await svc.record_hook(hook("PreToolUse", tool_name=tool))
            assert sub.queue.qsize() == 0  # held back inside the window
            assert (await svc.get_task(task.key)).session_activity == "started (startup)"
            [(session_id, timer)] = svc._activity_timers.items()
            loop = asyncio.get_running_loop()
            due = timer.when() - loop.time()
            assert 0 < due <= window + 1e-6  # the flush is due at the window's end
            timer.cancel()
            svc._flush_activity(session_id)
            await asyncio.gather(*svc._flushes)
            events = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
        assert [e.payload["activity"] for e in events] == ["Bash"]  # only the latest
        assert (await svc.get_task(task.key)).session_activity == "Bash"

        # A status change is never held back.
        with svc.bus.subscribe() as sub:
            await svc.record_hook(hook("Notification"))
            assert sub.queue.qsize() == 1
    finally:
        await svc.close()


async def test_one_status_event_per_change_names_every_bound_task(tmp_path: Path) -> None:
    # No coalescing window: every tool call reaches the session row, as when calls are seconds
    # apart. Before, each of these writes was one event per bound task (192 here).
    svc = Service(tmp_path / "db.sqlite", hook_activity_window=0)
    await svc.start()
    try:
        await svc.upsert_project("acme-shop", repo_path=CWD)
        keys = [
            (await svc.create_task("acme-shop", f"Task {n}", stage="dev", session=DESKTOP_A)).key
            for n in range(16)
        ]
        first = await svc.last_event_id()
        await svc.record_hook(hook("SessionStart"))
        for n in range(10):
            tool = ("Read", "Edit", "Bash", "Grep", "Glob")[n % 5]
            await svc.record_hook(hook("PreToolUse", tool_name=tool))
            await svc.record_hook(hook("PostToolUse", tool_name=tool))
        assert (await svc.get_task(keys[0])).session_activity == "Glob"  # the row follows
        await svc.record_hook(hook("Stop"))
        events = [
            e
            for e in await svc.events_since(first, limit=500)
            if e.kind == "session.status_changed"
        ]
        assert [e.payload["status"] for e in events] == ["working", "idle"]
        assert all(e.payload["keys"] == keys and e.task_id is None for e in events)
        assert all(e.payload["project"] == "acme-shop" and "key" not in e.payload for e in events)
        assert events[1].payload["previous"] == "working"

        # Activity alone is stored again once the last event is a minute old.
        await svc.record_hook(hook("PreToolUse", tool_name="Read"))
        svc._status_evented.clear()
        await svc.record_hook(hook("PreToolUse", tool_name="Edit"))
        await svc.record_hook(hook("PreToolUse", tool_name="Bash"))
        later = await svc.events_since(events[-1].id, limit=500)
        assert [(e.payload["status"], e.payload["activity"]) for e in later] == [
            ("working", "Read"),
            ("working", "Edit"),
        ]
    finally:
        await svc.close()


async def test_status_event_per_project_of_the_bound_tasks(service: Service) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    await service.upsert_project("demo-api")
    shop = await service.create_task("acme-shop", "Checkout", stage="dev", session=DESKTOP_A)
    api = await service.create_task("demo-api", "Tokens", stage="dev", session=DESKTOP_A)
    first = await service.last_event_id()
    await service.record_hook(hook("SessionStart"))
    events = [
        e for e in await service.events_since(first, limit=50) if e.kind == "session.status_changed"
    ]
    assert {(e.payload["project"], tuple(e.payload["keys"])) for e in events} == {
        ("acme-shop", (shop.key,)),
        ("demo-api", (api.key,)),
    }
    assert [e.id for e in await service.events_since(first, "demo-api")] == [
        e.id for e in events if e.payload["project"] == "demo-api"
    ]
    # The session works in acme-shop's repository: the bound task there links it by itself.
    linked = await service.events_since(first, "acme-shop", limit=50)
    assert [e.payload["how"] for e in linked if e.kind == "task.updated"] == ["auto"]


# --- endpoint ----------------------------------------------------------------


def test_endpoint_needs_the_token(client: TestClient, token: str) -> None:
    assert client.post("/hooks/claude-code", json=RECORDED["Stop"]).status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert (
        client.post("/hooks/claude-code", json=RECORDED["Stop"], headers=wrong).status_code == 401
    )
    foreign = {"Authorization": f"Bearer {token}", "Origin": "http://evil.example"}
    response = client.post("/hooks/claude-code", json=RECORDED["Stop"], headers=foreign)
    assert response.status_code == 403


def test_endpoint_answers_and_tells_the_session_its_id(client: TestClient, token: str) -> None:
    auth = {"Authorization": f"Bearer {token}"}
    response = client.post("/hooks/claude-code", json=RECORDED["SessionStart"], headers=auth)
    assert response.status_code == 200
    output = response.json()["hookSpecificOutput"]
    assert output["hookEventName"] == "SessionStart"
    assert CC_A in output["additionalContext"] and "hook_session" in output["additionalContext"]

    for event in ("PreToolUse", "Stop", "PostToolUse"):
        response = client.post("/hooks/claude-code", json=RECORDED[event], headers=auth)
        assert (response.status_code, response.content) == (204, b"")
    bad = client.post("/hooks/claude-code", content=b"{not json", headers=auth)
    assert bad.status_code == 400


def test_card_and_dialog_show_the_live_status(board: TestClient) -> None:
    service: Service = board.app.state.service
    task = run_in_app(board, bound_task, service)
    token = board.app.state.settings.token_path.read_text(encoding="utf-8").strip()
    auth = {"Authorization": f"Bearer {token}"}
    board.post("/hooks/claude-code", json=RECORDED["Notification"], headers=auth)
    card = board.get(f"/p/acme-shop/t/{task.key}/card").text
    assert 'class="status-dot dot-waiting"' in card
    view = board.get(f"/p/acme-shop/t/{task.key}/view").text
    assert "last activity: Claude needs your permission to use Bash" in view


# --- hook client ---------------------------------------------------------------


def _closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _silent_port() -> socket.socket:
    """A socket that accepts connections and never answers (a hung server)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    return sock


def test_hook_client_is_silent_and_quick_when_relaybay_is_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("t0ken\n", encoding="utf-8")
    body = json.dumps(RECORDED["Stop"]).encode()
    hung = _silent_port()
    try:
        for url in (
            f"http://127.0.0.1:{_closed_port()}/hooks/claude-code",
            f"http://127.0.0.1:{hung.getsockname()[1]}/hooks/claude-code",
        ):
            # A state-bearing event retries within the budget; an activity ping tries once.
            for event, limit in (("Stop", hook_client.BUDGET_SECONDS + 0.4), ("PostToolUse", 1.0)):
                payload = json.dumps(RECORDED[event]).encode()
                monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(payload)))
                started = time.monotonic()
                assert hook_client.main(["--url", url, "--token-file", str(token_file)]) == 0
                assert time.monotonic() - started < limit
    finally:
        hung.close()
    # Missing token file and broken arguments: still exit 0, still nothing printed.
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(body)))
    assert hook_client.main(["--url", "http://127.0.0.1:1/x", "--token-file", "missing"]) == 0
    assert hook_client.main([]) == 0
    assert capsys.readouterr().out == ""


def test_hook_command_against_stopped_and_running_server(live_server, tmp_path: Path) -> None:
    """The command exactly as setup writes it, run as a process like Claude Code runs it."""
    server = live_server()
    token_file = server.settings.token_path
    args = [sys.executable, "-I", "-m", "relaybay.hook_client", "--token-file", str(token_file)]
    start = json.dumps(RECORDED["SessionStart"]).encode()

    down = [*args, "--url", f"http://127.0.0.1:{_closed_port()}/hooks/claude-code"]
    started = time.monotonic()
    result = subprocess.run(down, input=start, capture_output=True, timeout=30, check=False)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    # The contract is Claude Code's own limit on the command; the client's budget is checked
    # in-process elsewhere. A cold Windows runner took 7.1 s to start the interpreter (#273).
    assert time.monotonic() - started < machine_setup.COMMAND_TIMEOUT

    up = [*args, "--url", f"{server.url}/hooks/claude-code"]
    result = subprocess.run(up, input=start, capture_output=True, timeout=30, check=False)
    assert result.returncode == 0
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert CC_A in context


def test_hook_client_adds_the_desktop_session_to_session_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", DESKTOP_A)
    start = json.dumps(RECORDED["SessionStart"]).encode()
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    sent = json.loads(hook_client.with_host_session(start))
    assert (sent["relaybay_host_session"], sent["relaybay_host_attended"]) == (DESKTOP_A, "1")
    stop = json.dumps(RECORDED["Stop"]).encode()
    assert hook_client.with_host_session(stop) is stop  # other events are not even parsed
    monkeypatch.delenv("CLAUDE_CODE_HOST_SESSION_ID")
    assert hook_client.with_host_session(start) is start


def test_http_hook_sends_the_desktop_session_as_a_header(board: TestClient) -> None:
    service: Service = board.app.state.service
    run_in_app(board, bound_task, service)
    token = board.app.state.settings.token_path.read_text(encoding="utf-8").strip()
    headers = {"Authorization": f"Bearer {token}", "X-Relaybay-Host-Session": DESKTOP_A}
    board.post("/hooks/claude-code", json=hook("SessionStart", CC_B), headers=headers)
    [row] = [r.session for r in run_in_app(board, service.list_sessions)]
    assert (row.external_id, row.cc_session_id, row.cc_exact) == (DESKTOP_A, CC_B, True)


def test_relaybay_hook_command_is_silent_when_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from relaybay import cli

    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"{}")))
    port = str(_closed_port())
    assert cli.main(["hook", "--home", str(tmp_path), "--port", port]) == 0
    assert capsys.readouterr() == ("", "")


def test_oversized_hook_input_is_dropped_quietly(client: TestClient, token: str) -> None:
    auth = {"Authorization": f"Bearer {token}"}
    big = hook("PreToolUse") | {"tool_input": {"content": "x" * (300 * 1024)}}
    response = client.post("/hooks/claude-code", json=big, headers=auth)
    assert response.status_code == 204
    assert client.post("/hooks/claude-code", json=hook("Stop"), headers=auth).status_code == 204


async def test_repeated_same_activity_is_held_back_too(tmp_path: Path) -> None:
    svc = Service(tmp_path / "db.sqlite", hook_activity_window=60)
    await svc.start()
    try:
        await bound_task(svc)
        await svc.record_hook(hook("PreToolUse", tool_name="Bash"))  # status change: written
        # Outside any pending window the same tool again is no change, but it restarts the
        # window, so a burst of identical calls is not written one by one.
        svc._activity_written.clear()
        await svc.record_hook(hook("PreToolUse", tool_name="Bash"))
        assert svc._activity_written  # window started by the unchanged activity
        with svc.bus.subscribe() as sub:
            for _ in range(5):
                await svc.record_hook(hook("PreToolUse", tool_name="Bash"))
            assert sub.queue.qsize() == 0
        assert len(svc._activity_pending) == 1  # held back, written once when the window ends
    finally:
        await svc.close()


async def test_status_event_readers_use_the_keys(service: Service) -> None:
    from relaybay.mcp_server.format import event_detail
    from relaybay.web.sse import format_event

    await service.upsert_project("acme-shop", repo_path=CWD)
    keys = [
        (await service.create_task("acme-shop", f"Task {n}", stage="dev", session=DESKTOP_A)).key
        for n in range(5)
    ]
    await service.record_hook(hook("SessionStart"))
    after = await service.last_event_id()
    await service.record_hook(hook("Notification"))
    [changed] = await service.events_since(after)
    assert event_detail(changed) == (
        f"{changed.payload['session']}: working → waiting · {', '.join(keys[:3])} +2"
    )
    data = json.loads(format_event(changed).split("data: ", 1)[1])
    assert data["keys"] == keys and data["project"] == "acme-shop"
    _, notices = await service.notifications(after)
    assert [n.kind for _, n in notices] == ["permission"]  # one notice, not one per task


async def test_held_back_activity_is_stored_when_the_event_window_ends(tmp_path: Path) -> None:
    svc = Service(tmp_path / "db.sqlite", hook_activity_window=0)
    svc.activity_event_window = 1.0  # three hooks fit in it on a slow CI runner
    await svc.start()
    try:
        task = await bound_task(svc)
        await svc.record_hook(hook("SessionStart"))
        with svc.bus.subscribe() as sub:
            for tool in ("Read", "Edit", "Grep"):
                await svc.record_hook(hook("PreToolUse", tool_name=tool))
            assert sub.queue.qsize() == 0  # inside the event window: only the row changes
            assert (await svc.get_task(task.key)).session_activity == "Grep"
            for _ in range(100):  # the trailing write runs in the background
                await asyncio.sleep(0.05)
                if sub.queue.qsize():
                    break
            events = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
        assert [(e.kind, e.payload["activity"]) for e in events] == [
            ("session.status_changed", "Grep")
        ]
    finally:
        await svc.close()


def test_a_run_id_from_0_11_is_not_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """A `claude` started by 0.11's runner still has RELAYBAY_RUN_ID: its hooks report as an
    ordinary session."""
    monkeypatch.delenv("CLAUDE_CODE_HOST_SESSION_ID", raising=False)
    monkeypatch.setenv("RELAYBAY_RUN_ID", "12")
    start = json.dumps(RECORDED["SessionStart"]).encode()
    assert hook_client.with_host_session(start) is start
    pre = json.dumps(RECORDED["PreToolUse"]).encode()
    assert hook_client.with_host_session(pre) is pre


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("idle_prompt", "idle"),
        ("permission_prompt", "waiting"),
        ("elicitation_dialog", "waiting"),
        ("auth_success", "waiting"),
        (None, "waiting"),
    ],
)
def test_a_notification_waits_only_when_it_asks_the_user(kind: str | None, status: str) -> None:
    payload = hook("Notification") | ({"notification_type": kind} if kind else {})
    parsed = parse_hook(payload)
    assert parsed is not None and parsed.status == status


# --- binding at start (design 0026) ---------------------------------------------------------

DESKTOP_C = f"local_{uuid.UUID(int=3)}"
LAUNCH = "mcp__ccd_session__start_session"


def started(cc_id: str, desktop: str, attended: str | None = "1", **extra: Any) -> dict[str, Any]:
    fields = {"relaybay_host_session": desktop}
    if attended is not None:
        fields["relaybay_host_attended"] = attended
    return hook("SessionStart", cc_id, **fields, **extra)


def launch(tool_input: Any, child: str = DESKTOP_B, cc_id: str = CC_A, **extra: Any):
    return hook(
        "PostToolUse",
        cc_id,
        tool_name=LAUNCH,
        tool_input=tool_input,
        tool_response=[{"type": "text", "text": f"Started session {child}"}],
        **extra,
    )


async def unbound_reasons(service: Service, key: str) -> list[tuple[str, str | None, str | None]]:
    async with service._r.execute(
        "SELECT s.name, b.bound_by, b.unbound_reason FROM task_session b"
        " JOIN session s ON s.id = b.session_id JOIN task t ON t.id = b.task_id"
        " WHERE t.key = ? ORDER BY b.id",
        (key,),
    ) as cur:
        return [(r[0], r[1], r[2]) for r in await cur.fetchall()]


async def launches(service: Service) -> list[dict[str, Any]]:
    return [e.payload for e in await service.events_since(0) if e.kind == "session.launched"]


async def test_a_first_hook_with_an_unknown_desktop_id_creates_and_links_it(
    service: Service,
) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    first = await service.record_hook(started(CC_A, DESKTOP_A, source="startup"))
    assert first is not None and (first.external_id, first.kind) == (DESKTOP_A, "desktop")
    assert first.cc_session_id == CC_A and first.cc_exact
    assert [s.name for s in await service.unlinked_hook_sessions()] == []
    # Comments reach it from its first turn, with no hook_session passed by the agent.
    task = await service.create_task("acme-shop", "Checkout", session=DESKTOP_A)
    await service.add_owner_comment(task.key, "Hello from the board")
    answer = await service.hook_answer(hook("PreToolUse"))
    assert answer is not None and "Hello from the board" in str(answer)


@pytest.mark.parametrize("attended", ["0", "", None])
async def test_a_first_hook_not_from_the_window_creates_no_desktop_session(
    service: Service, attended: str | None
) -> None:
    """A `claude` a desktop session's tools started ("0"), or an older desktop app that does not
    say (empty or missing), is never taken for a new window."""
    await service.upsert_project("acme-shop", repo_path=CWD)
    found = await service.record_hook(started(CC_A, DESKTOP_A, attended=attended))
    assert found is not None and found.external_id is None
    assert all(r.session.external_id is None for r in await service.list_sessions())


async def test_a_first_hook_never_takes_an_id_another_session_linked_itself(
    service: Service,
) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    await service.create_task("acme-shop", "Theirs", session="worker", hook_session=CC_B)
    await service.record_hook(hook("SessionStart", CC_B))
    found = await service.record_hook(started(CC_B, DESKTOP_C, source="resume"))
    assert found is not None and found.name == "worker" and found.external_id is None
    assert all(r.session.external_id != DESKTOP_C for r in await service.list_sessions())


async def coordinator_with_cards(service: Service, *titles: str) -> list[Any]:
    """A desktop coordinator (its hooks linked from the first one) that created the cards."""
    await service.upsert_project("acme-shop", repo_path=CWD)
    await service.record_hook(started(CC_A, DESKTOP_A))
    return [
        await service.create_task("acme-shop", title, stage="dev", session=DESKTOP_A)
        for title in titles
    ]


async def test_a_launch_binds_the_card_of_its_first_line_when_it_names_others(
    service: Service,
) -> None:
    """#276: the prompt names other open cards as context; its first line names the card."""
    task, other, third = await coordinator_with_cards(service, "Incubator", "Roles", "Helper")
    prompt = (
        f"\n{task.key}: build the incubator method.\n"
        f"Merge points with {other.key} and {third.key} are listed in the spec."
    )
    await service.record_hook(launch({"prompt": prompt, "cwd": CWD}))
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_B
    assert (await service.get_task(other.key)).session_external_id == DESKTOP_A
    assert (await launches(service))[-1]["card"] == task.key

    # Two cards in the first line (or none there) still bind nothing.
    both = f"{other.key} and {third.key}: compare them.\nAlso see {task.key}."
    await service.record_hook(launch({"title": "Compare", "prompt": both}, child=DESKTOP_C))
    assert (await launches(service))[-1]["unbound"] == "3 open cards named"


async def test_a_launch_naming_one_open_card_binds_the_new_session(service: Service) -> None:
    [task] = await coordinator_with_cards(service, "Checkout")
    prompt = f"Work the card {task.key}: read task_context first.\nBranch feat/{task.key}-retry"
    await service.record_hook(launch({"prompt": prompt, "cwd": CWD}))
    bound = await service.get_task(task.key)
    assert bound.session_external_id == DESKTOP_B
    assert await unbound_reasons(service, task.key) == [
        (DESKTOP_A, DESKTOP_A, "handed_over"),
        (DESKTOP_B, "launch", None),
    ]
    [event] = await launches(service)
    assert (event["child"], event["card"]) == (DESKTOP_B, task.key)
    assert prompt not in json.dumps(event)  # nothing of the input is kept
    rebound = [e for e in await service.events_since(0) if e.kind == "task.session_bound"][-1]
    assert (rebound.payload["how"], rebound.payload["previous"]) == ("launch", DESKTOP_A)
    child = next(
        r.session for r in await service.list_sessions() if r.session.external_id == DESKTOP_B
    )
    starter = next(
        r.session for r in await service.list_sessions() if r.session.external_id == DESKTOP_A
    )
    assert child.launched_by == starter.id and child.cc_session_id is None

    # The new session's own first hook links its Claude Code id to it: the order does not matter.
    linked = await service.record_hook(started(CC_B, DESKTOP_B))
    assert linked is not None and linked.id == child.id and linked.cc_exact
    # A replay of the same launch adds a second row and changes nothing else.
    await service.record_hook(launch({"prompt": prompt}))
    assert len(await unbound_reasons(service, task.key)) == 2


async def test_the_new_sessions_first_hook_may_come_before_the_launch(service: Service) -> None:
    [task] = await coordinator_with_cards(service, "Checkout")
    child = await service.record_hook(started(CC_B, DESKTOP_B))
    assert child is not None and child.external_id == DESKTOP_B and child.cc_exact
    await service.record_hook(launch({"message": {"text": [f"Please take {task.key}"]}}))
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_B
    found = next(r.session for r in await service.list_sessions() if r.session.id == child.id)
    assert found.launched_by is not None and found.cc_session_id == CC_B


@pytest.mark.parametrize(
    ("words", "why"),
    [
        ("Look around the repository", "no open card named"),
        ("Take acme-shop-1 and acme-shop-2", "2 open cards named"),
        ("Close the old acme-shop-3", "no open card named"),  # done
        ("Not a card: xacme-shop-1, acme-shop-99, demo-api-1", "no open card named"),
    ],
)
async def test_a_launch_binds_nothing_without_exactly_one_open_card(
    service: Service, words: str, why: str
) -> None:
    first, second, closed = await coordinator_with_cards(service, "One", "Two", "Closed")
    await service.set_stage(closed.key, "done")
    await service.record_hook(launch({"prompt": words}))
    for task in (first, second, closed):
        assert (await service.get_task(task.key)).session_external_id == DESKTOP_A
    [event] = await launches(service)
    assert event["unbound"] == why and "card" not in event
    # The started session exists anyway, with who started it.
    child = next(
        r.session for r in await service.list_sessions() if r.session.external_id == DESKTOP_B
    )
    assert child.launched_by is not None


async def test_a_closed_key_next_to_one_open_card_binds_the_open_one(service: Service) -> None:
    done, todo = await coordinator_with_cards(service, "Done", "Todo")
    await service.set_stage(done.key, "done")
    await service.record_hook(launch({"prompt": f"{done.key} is finished; now {todo.key}"}))
    assert (await service.get_task(todo.key)).session_external_id == DESKTOP_B
    assert (await service.get_task(done.key)).session_external_id == DESKTOP_A


@pytest.mark.parametrize("holder", ["live", "ended", "no hooks", "plain name"])
async def test_a_launch_never_takes_a_card_another_session_holds(
    service: Service, holder: str
) -> None:
    """Only the starter's own card (or one nobody holds) is handed over; any other holder keeps
    it, live or not, and no `handed_over` is recorded."""
    [task] = await coordinator_with_cards(service, "Held")
    name = "worker" if holder == "plain name" else DESKTOP_C
    await service.unbind_session(task.key)  # a plain name would become the holder's alias
    await service.bind_session(task.key, name)
    if holder in ("live", "ended"):
        await service.record_hook(started(CC_B, DESKTOP_C))
    if holder == "ended":
        await service.record_hook(hook("SessionEnd", CC_B))
    await service.record_hook(launch({"prompt": f"Also look at {task.key}"}))
    current = await service.get_task(task.key)
    assert current.session_name == name or current.session_external_id == name
    [event] = await launches(service)
    assert event["unbound"] == f"{task.key} is bound to {name}"
    assert all(r[2] != "handed_over" for r in await unbound_reasons(service, task.key))


async def test_a_launch_binds_a_card_nobody_holds(service: Service) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    await service.record_hook(started(CC_A, DESKTOP_A))
    task = await service.create_task(
        "acme-shop", "Free", stage="dev", session=DESKTOP_A, bind=False
    )
    await service.record_hook(launch({"prompt": f"Pick up {task.key}"}))
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_B
    assert await unbound_reasons(service, task.key) == [(DESKTOP_B, "launch", None)]


async def test_a_launch_naming_an_older_live_session_binds_nothing(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first desktop id in the answer decides: one the board met long before, live with its
    own hooks, is not the session this launch started."""
    from relaybay import service as service_module

    [task] = await coordinator_with_cards(service, "Checkout")
    await service.record_hook(started(CC_B, DESKTOP_C))  # an older live window
    monkeypatch.setattr(service_module, "LAUNCH_NEW_SECONDS", -3600)
    await service.record_hook(launch({"prompt": f"Work {task.key}"}, DESKTOP_C))
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_A
    [event] = await launches(service)
    assert event["unbound"] == f"{DESKTOP_C} is a live session started before this launch"


async def test_a_launch_naming_a_session_another_one_started_binds_nothing(
    service: Service,
) -> None:
    [task] = await coordinator_with_cards(service, "Checkout")
    await service.record_hook(launch({"prompt": "Look around"}, DESKTOP_C))  # started by A
    await service.record_hook(started(CC_B, DESKTOP_B))  # another window
    await service.record_hook(launch({"prompt": f"Work {task.key}"}, DESKTOP_C, cc_id=CC_B))
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_A
    assert (await launches(service))[-1]["unbound"] == f"{DESKTOP_C} was started by {DESKTOP_A}"


async def test_a_launch_from_a_subagent_or_a_nested_claude(service: Service) -> None:
    """A subagent's tool call carries its parent's session id: the parent hands its card over. A
    nested `claude` has its own id (a plain session): the card its window holds is not its own."""
    first, second = await coordinator_with_cards(service, "By a subagent", "By a nested claude")
    await service.record_hook(
        launch({"prompt": f"Do {first.key}"}, agent_id="a1b2", agent_type="general-purpose")
    )
    assert (await service.get_task(first.key)).session_external_id == DESKTOP_B
    nested = "3c1e2d4f-0000-4000-8000-000000000009"
    await service.record_hook(started(nested, DESKTOP_A, attended="0"))
    await service.record_hook(launch({"prompt": f"Do {second.key}"}, DESKTOP_C, cc_id=nested))
    assert (await service.get_task(second.key)).session_external_id == DESKTOP_A
    assert (await launches(service))[-1]["unbound"] == f"{second.key} is bound to {DESKTOP_A}"


async def test_a_replayed_launch_older_than_the_cards_binding_binds_nothing(
    service: Service,
) -> None:
    [task] = await coordinator_with_cards(service, "Rebound")
    await asyncio.sleep(0.01)
    old = "2020-01-01T00:00:00.000+00:00"
    await service.record_hook(launch({"prompt": task.key}, relaybay_spooled_at=old))
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_A
    [event] = await launches(service)
    assert event["unbound"] == f"{task.key} was bound again after this launch"


def test_launch_card_keys_reads_only_known_keys_in_strings() -> None:
    from relaybay.domain.hooks import launch_card_keys

    payload = launch(
        {
            "prompt": "Take ACME-SHOP-12, then acme-shop-012 and demo-api-3.",
            "nested": [{"deep": "see acme-shop-12-notes and x-acme-shop-4"}, 7, None],
            "acme-shop-5": "keys are not read, only values",
        }
    )
    assert launch_card_keys(payload, ["acme-shop", "shop"]) == {"acme-shop-12"}
    assert launch_card_keys(payload, []) == set()
    assert launch_card_keys(
        hook("PostToolUse", tool_input={"p": "acme-shop-1"}), ["acme-shop"]
    ) == (set())
    long = {"prompt": "x" * (64 * 1024) + " acme-shop-1"}
    assert launch_card_keys(launch(long), ["acme-shop"]) == set()  # past the bounded walk


@pytest.mark.parametrize(
    "fields",
    [
        # A worktree folder named after another card is not where the launch says its card.
        {"cwd": "/worktrees/{one}", "prompt": "Fix checkout.\nYour card is {two}."},
        # A stacked launch: the branch it is cut from names the parent card.
        {
            "title": "Checkout retry",
            "prompt": "Fix checkout retry.\nCard {two}; stacked on {one}.",
            "source_branch": "fix/{one}-payments",
        },
        {"prompt": "Fix checkout retry.\nCard {two}; stacked on {one}.", "branch_name": "{one}"},
        {"title": "{one} follow-up", "prompt": "Fix checkout retry.\nCard {two}; after {one}."},
    ],
)
async def test_only_the_prompts_first_line_picks_the_card_of_several(
    service: Service, fields: dict[str, str]
) -> None:
    """Of several open cards, only the first line of `prompt` decides; a title, a folder or a
    branch naming one of them does not."""
    one, two = await coordinator_with_cards(service, "One", "Two")
    tool_input = {k: v.format(one=one.key, two=two.key) for k, v in fields.items()}
    await service.record_hook(launch(tool_input))
    for task in (one, two):
        assert (await service.get_task(task.key)).session_external_id == DESKTOP_A
    assert (await launches(service))[-1]["unbound"] == "2 open cards named"


async def test_a_title_or_branch_still_names_the_only_open_card(service: Service) -> None:
    one, closed = await coordinator_with_cards(service, "One", "Closed")
    await service.set_stage(closed.key, "done")
    await service.record_hook(
        launch({"title": "Retry", "prompt": "Fix it.", "branch_name": f"{one.key}-retry"})
    )
    assert (await service.get_task(one.key)).session_external_id == DESKTOP_B


@pytest.mark.parametrize("named", [True, False])
async def test_a_key_cut_by_the_scan_budget_names_no_card(service: Service, named: bool) -> None:
    """The walk stops at 64 KiB: `acme-shop-10` cut to `acme-shop-1` is not card 1."""
    cards = await coordinator_with_cards(service, *[f"C{i}" for i in range(1, 11)])
    first, second, tenth = cards[0], cards[1], cards[9]
    head = f"notes\nsee {second.key}\n" if named else "notes\n"
    context = head + "x" * (64 * 1024 - len(head) - len(first.key))
    await service.record_hook(launch({"context": context, "prompt": f"{tenth.key}: do it"}))
    assert (await service.get_task(first.key)).session_external_id == DESKTOP_A
    assert (await service.get_task(tenth.key)).session_external_id == DESKTOP_A
    event = (await launches(service))[-1]
    if named:  # the one whole key left is the only open card named
        assert event.get("card") == second.key
    else:
        assert event["unbound"] == "no open card named"


def test_launch_card_keys_drops_a_match_at_the_end_of_a_cut_string() -> None:
    from relaybay.domain.hooks import launch_card_keys

    pad = "x" * (64 * 1024 - len(" acme-shop-1")) + " "
    whole = {"prompt": pad + "acme-shop-1"}
    assert launch_card_keys(launch(whole), ["acme-shop"]) == {"acme-shop-1"}  # not cut
    cut = {"prompt": pad + "acme-shop-10"}
    assert launch_card_keys(launch(cut), ["acme-shop"]) == set()


async def test_a_hook_id_passed_as_session_is_never_an_author(service: Service) -> None:
    from relaybay.db import repo as db
    from relaybay.mcp_server import format as fmt

    [task] = await coordinator_with_cards(service, "Checkout")
    await service.add_report(task.key, "inspected · S · x", session=CC_A, hook_session=CC_A)
    [report] = await db.list_reports(service._r, task.id, 5)
    assert report.author == DESKTOP_A
    events = await service.events_since(0)
    assert [e.actor for e in events if e.kind == "report.added"] == [DESKTOP_A]
    assert all(CC_A not in (e.actor or "") for e in events)
    assert CC_A not in fmt.task_detail(await service.task_detail(task.key))


async def test_a_guessed_hook_id_passed_as_session_is_its_desktop_session(
    service: Service,
) -> None:
    """The folder guess linked the id: passed as session and hook_session it is that desktop
    session, now linked exactly, and never a new session named by the id."""
    from relaybay.db import repo as db
    from relaybay.mcp_server import format as fmt

    await service.upsert_project("acme-shop", repo_path=CWD)
    task = await service.create_task(
        "acme-shop", "Checkout", stage="dev", session=DESKTOP_A, session_title="Checkout desk"
    )
    await service.record_hook(hook("Stop", CC_A))  # linked by the folder guess only
    [row] = [r.session for r in await service.list_sessions() if r.session.cc_session_id == CC_A]
    assert row.external_id == DESKTOP_A and not row.cc_exact
    count = len(await service.list_sessions())
    await service.add_report(task.key, "inspected · S · x", session=CC_A, hook_session=CC_A)
    [report] = await db.list_reports(service._r, task.id, 5)
    assert report.author == "Checkout desk"
    events = await service.events_since(0)
    assert [e.actor for e in events if e.kind == "report.added"] == ["Checkout desk"]
    assert all(CC_A not in (e.actor or "") for e in events)
    assert CC_A not in fmt.task_detail(await service.task_detail(task.key))
    sessions = [r.session for r in await service.list_sessions()]
    assert len(sessions) == count and all(s.name != CC_A for s in sessions)
    [row] = [s for s in sessions if s.cc_session_id == CC_A]
    assert row.external_id == DESKTOP_A and row.cc_exact
    assert (await service.get_task(task.key)).session_external_id == DESKTOP_A


async def test_a_report_and_its_stage_move_have_one_actor(service: Service) -> None:
    [task] = await coordinator_with_cards(service, "Checkout")
    await service.add_report_checked(
        task.key, "changed · S · x", session="reviewer", hook_session=CC_A, stage="test"
    )
    events = await service.events_since(0)
    [added] = [e.actor for e in events if e.kind == "report.added"]
    [moved] = [e.actor for e in events if e.kind == "task.stage_changed"]
    assert added == moved == f"reviewer (in {DESKTOP_A})"


async def test_a_long_caller_name_keeps_the_session_it_is_in(service: Service) -> None:
    from relaybay.db import repo as db
    from relaybay.service import NAME_MAX

    [task] = await coordinator_with_cards(service, "Checkout")
    await service.add_report(task.key, "inspected · S · x", session="r" * 100, hook_session=CC_A)
    [report] = await db.list_reports(service._r, task.id, 5)
    assert report.author.endswith(f" (in {DESKTOP_A})") and len(report.author) <= NAME_MAX


async def test_a_long_session_name_is_cut_inside_the_author(service: Service) -> None:
    """A desktop session name near the limit: the caller's name and the closing paren stay."""
    from relaybay.db import repo as db
    from relaybay.service import NAME_MAX

    [task] = await coordinator_with_cards(service, "Checkout")
    await service.update_task(
        task.key, {"next_step": "Pay"}, session=DESKTOP_A, session_title="d" * NAME_MAX
    )
    await service.add_report(task.key, "inspected · S · x", session="r" * 100, hook_session=CC_A)
    [report] = await db.list_reports(service._r, task.id, 5)
    caller, _, inner = report.author.partition(" (in ")
    assert len(report.author) <= NAME_MAX and report.author.endswith(")")
    assert caller and set(caller) == {"r"} and inner[:-1] and set(inner[:-1]) == {"d"}


@pytest.mark.parametrize("hook_session", [CC_A, None])
async def test_a_no_op_write_with_a_new_title_renames_the_session(
    service: Service, hook_session: str | None
) -> None:
    await service.upsert_project("acme-shop", repo_path=CWD)
    await service.record_hook(started(CC_A, DESKTOP_A))
    task = await service.create_task(
        "acme-shop",
        "Checkout",
        stage="dev",
        next_step="Pay",
        session=DESKTOP_A,
        session_title="Old title",
    )
    saved = await service.update_task(
        task.key,
        {"next_step": "Pay"},
        session=DESKTOP_A,
        session_title="New title",
        hook_session=hook_session,
    )
    assert saved.version == task.version
    assert saved.session_name == "New title"
    assert (await service.get_task(task.key)).session_name == "New title"
    # An open board refreshes the session's row by this event: the card itself did not change.
    last = (await service.events_since(0))[-1]
    assert (last.kind, last.actor, last.payload.get("session")) == (
        "session.seen",
        "New title",
        "New title",
    )
    # The board card and the task page of the bound card filter by project and key.
    project = await service.get_project("acme-shop")
    assert last.project_id == project.id
    assert (last.payload.get("project"), last.payload.get("keys")) == ("acme-shop", [task.key])


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        (f"{CC_A} (in Checkout desk)", "Checkout desk"),
        # The old writer cut the combined value to the name limit: no closing paren.
        (f"{CC_A} (in Checkout desk with a long ti", "Checkout desk with a long ti"),
        (f"{CC_A} (in Line one\nline two)", "Line one\nline two"),
        (f"{CC_A} (in Fix the cart (UI))", "Fix the cart (UI)"),
        ("reviewer (in Checkout desk)", "reviewer (in Checkout desk)"),
        (f"x{CC_A} (in Checkout desk)", f"x{CC_A} (in Checkout desk)"),
    ],
)
def test_shown_author_reads_every_legacy_hook_id_form(stored: str, shown: str) -> None:
    from relaybay.domain.hooks import shown_author

    assert shown_author(stored) == shown


async def test_an_author_written_as_hook_id_in_a_session_prints_as_the_session(
    service: Service,
) -> None:
    """Rows written before the fix carry `<hook id> (in <session>)`; every read shows only the
    session's name, and nothing in the store changes."""
    from relaybay.mcp_server import format as fmt

    [task] = await coordinator_with_cards(service, "Checkout")
    await service.add_report(task.key, "inspected · S · x", session="old", hook_session=CC_A)
    await service.add_agent_comment(task.key, "a note", session="old")
    legacy = f"{CC_A} (in Checkout desk)"
    async with service._tx() as tx:
        await tx.conn.execute("UPDATE report SET author = ?", (legacy,))
        await tx.conn.execute("UPDATE event SET actor = ?", (legacy,))
        await tx.conn.execute("UPDATE comment SET author = ?", (legacy,))
    detail = fmt.task_detail(await service.task_detail(task.key))
    events = fmt.events(await service.events_since(0), 0)
    context = await service.task_context(task.key)
    comments = fmt.comments(*await service.list_comments(task.key))
    shown = (detail, events, context, comments)
    assert all(CC_A not in text for text in shown)
    assert all("Checkout desk" in text for text in (detail, events, comments))
    async with service._tx() as tx:
        cursor = await tx.conn.execute("SELECT author FROM report")
        assert [row[0] for row in await cursor.fetchall()] == [legacy]
