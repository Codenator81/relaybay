"""Step order on a living plan: plan_step_add at a position, plan_step_move, the numbering,
what a move keeps, the history diff, the MCP tools and the board."""

from collections.abc import Callable

import pytest
from starlette.testclient import TestClient

from relaybay.domain.errors import NotFoundError, ValidationError
from relaybay.domain.plan import acceptance_line, placed, reminder_line, title_diff
from relaybay.service import Service
from tests.conftest import LiveServer, run_in_app
from tests.test_mcp import call
from tests.test_mcp import connect as mcp_connect
from tests.test_plan import STEPS, planned


async def titles(svc: Service, key: str) -> list[tuple[int, str]]:
    _, plan, _ = await svc.plan(key)
    return [(s.position, s.title) for s in plan.steps]


def test_title_diff_shows_a_move_as_one_line() -> None:
    def diff(before: str, after: str, added: set[int] | None = None) -> list[str]:
        return title_diff(list(before), list(after), added, by_title=True)

    assert diff("ABCDE", "AEBCD") == ["~ 2. E (moved from 5)"]
    assert diff("AB", "BA") == ["~ 1. B (moved from 2)"]
    assert diff("ABCD", "ABXCD", {3}) == ["+ 3. X (added after acceptance)"]
    assert diff("ABC", "AC") == ["- 2. B"]
    # A step added after acceptance and later moved is still one move line.
    assert diff("ABCX", "XABC", {1}) == ["~ 1. X (moved from 4)"]
    # A step that ends where it was is not listed.
    assert "~ 2. B (moved from 2)" not in diff("ABC", "CBA")
    # plan_set matches steps by position, so its diff lists every shifted step.
    assert title_diff(list("ABC"), list("XABC")) == [
        "- 1. A",
        "+ 1. X",
        "- 2. B",
        "+ 2. A",
        "- 3. C",
        "+ 3. B",
        "+ 4. C",
    ]


def test_placed_names_the_position_or_refuses() -> None:
    assert placed(3, None, None) == 4
    assert placed(3, 1, None) == 2
    assert placed(3, None, 1) == 1
    assert placed(3, 3, None) == 4
    with pytest.raises(ValidationError, match="not both"):
        placed(3, 1, 2)
    with pytest.raises(ValidationError, match=r"after 4 is outside the plan: it has 3 steps"):
        placed(3, 4, None)
    with pytest.raises(ValidationError, match=r"before 0 is outside the plan"):
        placed(3, None, 0)
    with pytest.raises(ValidationError, match="has no steps"):
        placed(0, 1, None)


async def test_insert_after_a_step_on_an_accepted_plan(service: Service) -> None:
    key = await planned(service, "dev")
    await service.accept_plan(key, actor="owner")
    await service.update_plan_step(key, 2, "done", conformance="deviation: split", outcome="ok")
    with service.bus.subscribe() as sub:
        task, step = await service.add_plan_step(key, "Review", reason="before report", after=1)
        kinds = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
    assert task.plan_status == "accepted" and task.plan_accepted_by == "owner"
    assert (step.position, step.status) == (2, "pending")
    assert step.added_after_acceptance_at is not None
    assert await titles(service, key) == [
        (1, "Migration and model"),
        (2, "Review"),
        (3, "Address book page"),
        (4, "Picker at checkout"),
    ]
    _, plan, _ = await service.plan(key)
    kept = plan.steps[2]
    assert (kept.status, kept.conformance, kept.outcome) == ("done", "deviation: split", "ok")
    added = next(e for e in kinds if e.kind == "plan.step_added")
    assert added.payload["position"] == 2
    _, history = await service.plan_history(key)
    assert history[0][0].reason == "step 2 added after acceptance: before report"
    assert history[0][1] == ["+ 2. Review (added after acceptance)"]
    # before=1 puts a step first.
    _, first = await service.add_plan_step(key, "Kickoff", reason="owner asked", before=1)
    assert first.position == 1
    assert [p for p, _ in await titles(service, key)] == [1, 2, 3, 4, 5]


async def test_insert_out_of_range_is_refused_and_writes_nothing(service: Service) -> None:
    key = await planned(service)
    for kwargs in ({"after": 4}, {"before": 4}, {"after": 0}, {"after": 1, "before": 2}):
        with pytest.raises(ValidationError):
            await service.add_plan_step(key, "X", reason="r", **kwargs)
    assert len(await titles(service, key)) == 3
    _, history = await service.plan_history(key)
    assert len(history) == 1
    empty = await service.create_task("acme-shop", "Empty")
    with pytest.raises(ValidationError, match="has no steps"):
        await service.add_plan_step(empty.key, "X", reason="r", after=1)


async def test_move_keeps_status_checkpoint_mark_and_acceptance(service: Service) -> None:
    key = await planned(service, "dev")
    await service.accept_plan(key, actor="owner")
    _, extra = await service.add_plan_step(key, "Final review", reason="owner asked")
    await service.update_plan_step(
        key, 4, "done", conformance="deviation: earlier", outcome="clean", link="https://x/pr/1"
    )
    await service.update_plan_step(key, 1, "in_progress")
    with service.bus.subscribe() as sub:
        task, moved, old = await service.move_plan_step(
            key, 4, before=2, reason="the review runs before the report"
        )
        kinds = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
    assert old == 4 and moved.position == 2 and moved.id == extra.id
    assert task.plan_status == "accepted" and task.stage == "dev"
    assert (moved.status, moved.conformance, moved.outcome, moved.link) == (
        "done",
        "deviation: earlier",
        "clean",
        "https://x/pr/1",
    )
    assert moved.added_reason == "owner asked" and moved.added_after_acceptance_at
    assert await titles(service, key) == [
        (1, "Migration and model"),
        (2, "Final review"),
        (3, "Address book page"),
        (4, "Picker at checkout"),
    ]
    _, plan, _ = await service.plan(key)
    assert plan.steps[0].status == "in_progress"
    event = next(e for e in kinds if e.kind == "plan.step_moved")
    assert (event.payload["from"], event.payload["to"]) == (4, 2)
    assert event.payload["reason"] == "the review runs before the report"
    assert "task.stage_changed" not in [e.kind for e in kinds]
    _, history = await service.plan_history(key)
    newest, diff = history[0]
    assert newest.reason == "step 4 'Final review' moved to 2: the review runs before the report"
    assert diff == ["~ 2. Final review (moved from 4)"]
    assert newest.body["status"] == "accepted"
    # The hook lines name the new numbers.
    line = reminder_line(key, "dev", plan, [])
    assert line is not None and "step 1/4 'Migration and model'" in line
    await service.update_plan_step(key, 1, "done", conformance="as planned")
    _, plan, _ = await service.plan(key)
    assert acceptance_line(key, plan).endswith("go on with step 3.")


async def test_move_down_and_to_the_end(service: Service) -> None:
    key = await planned(service)
    _, moved, old = await service.move_plan_step(key, 1, after=3, reason="later")
    assert (old, moved.position) == (1, 3)
    assert [t for _, t in await titles(service, key)] == [
        "Address book page",
        "Picker at checkout",
        "Migration and model",
    ]
    _, moved, old = await service.move_plan_step(key, 3, after=1, reason="back")
    assert (old, moved.position) == (3, 2)
    assert (await service.get_task(key)).plan_status == "draft"


async def test_move_refusals_and_no_op(service: Service) -> None:
    key = await planned(service)
    with pytest.raises(ValidationError, match="needs after or before"):
        await service.move_plan_step(key, 1, reason="r")
    with pytest.raises(ValidationError, match="needs a reason"):
        await service.move_plan_step(key, 1, after=2)
    with pytest.raises(ValidationError, match="after or before itself"):
        await service.move_plan_step(key, 2, after=2, reason="r")
    with pytest.raises(ValidationError, match=r"before 9 is outside the plan: it has 3 steps"):
        await service.move_plan_step(key, 1, before=9, reason="r")
    with pytest.raises(NotFoundError, match="has no plan step 7"):
        await service.move_plan_step(key, 7, after=1, reason="r")
    _, step, old = await service.move_plan_step(key, 2, after=1, reason="already there")
    assert old is None and step.position == 2
    _, history = await service.plan_history(key)
    assert len(history) == 1
    done = await planned(service, stage="done")
    with pytest.raises(ValidationError, match="the task is done: reopen it"):
        await service.move_plan_step(done, 1, after=2, reason="r")


async def test_mcp_insert_and_move(live_server: Callable[[], LiveServer]) -> None:
    live = live_server()
    async with mcp_connect(live) as session:
        await call(session, "project_upsert", slug="acme-shop")
        await call(session, "task_create", project="acme-shop", title="Saved addresses")
        key = "acme-shop-1"
        await call(session, "plan_set", task=key, steps=STEPS)
        await call(session, "plan_accept", task=key, session="coordinator")
        text = await call(
            session, "plan_step_add", task=key, title="Review", reason="owner asked", after=1
        )
        assert "Step 2 'Review' added to the plan of **acme-shop-1** (pending)" in text
        assert "steps 3..4 were renumbered" in text
        text = await call(session, "plan_step_move", task=key, step=2, after=4, reason="later")
        assert "Step 2 'Review' of **acme-shop-1** moved to 4; steps 2..4 were renumbered" in text
        assert "accepted state are kept" in text
        text = await call(session, "plan_get", task=key)
        assert "4. [pending] Review (added after acceptance by" in text
        assert "Status: accepted" in text
        args = {"task": key, "title": "X", "reason": "r", "after": 9}
        result = await session.call_tool("plan_step_add", args)
        assert result.is_error
        assert "after 9 is outside the plan: it has 4 steps" in result.content[0].text
        events = await call(session, "events_since", since_id=0)
        assert "step 2 → 4 Review: later" in events


def test_board_shows_the_new_order(board: TestClient) -> None:
    service: Service = board.app.state.service
    key = run_in_app(board, planned, service, "dev")
    run_in_app(board, service.accept_plan, key)
    run_in_app(board, service.add_plan_step, key, "Final review", reason="owner asked")
    run_in_app(board, service.move_plan_step, key, 4, before=1, reason="review first")
    panel = board.get(f"/p/acme-shop/t/{key}/plan").text
    assert panel.index("Final review") < panel.index("Migration and model")
    assert '<span class="muted">1.</span> Final review' in panel
    assert "~ 1. Final review (moved from 4)" in panel and "diff-move" in panel
    assert "Accept plan" not in panel
