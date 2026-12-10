"""Board: server-rendered pages and HTMX fragments, login, SSE endpoint, Integrations."""

import asyncio
import base64
import binascii
import hashlib
import ipaddress
import json
import logging
import secrets
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Form, Header, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.templating import Jinja2Templates
from starlette.responses import StreamingResponse

from relaybay import __version__, machine_setup
from relaybay.config import Settings
from relaybay.domain import approvals as arules
from relaybay.domain import digest as digests
from relaybay.domain import doc_index, guard, timelog
from relaybay.domain import memory as mem
from relaybay.domain.annotations import BODY_MAX as ANNOTATION_BODY_MAX
from relaybay.domain.annotations import COLOURS
from relaybay.domain.areas import AREA_COLORS, ProjectArea
from relaybay.domain.backlog import ASSIGNEE_MAX, KINDS, NO_KIND, QUERY_MAX
from relaybay.domain.code import REPO_KINDS, vscode_url
from relaybay.domain.comments import COMMENT_MAX
from relaybay.domain.doc_index import IndexedSection
from relaybay.domain.errors import (
    ConfirmationNeeded,
    ConflictError,
    DomainError,
    NotFoundError,
    ValidationError,
)
from relaybay.domain.hooks import shown_author
from relaybay.domain.models import Task
from relaybay.domain.review import MB
from relaybay.domain.rules import rules_markdown
from relaybay.domain.stages import BOARD_PAGES, STAGES, Stage, parse_stage
from relaybay.domain.tasks import archived_since, is_archived
from relaybay.mcp_server import format as fmt
from relaybay.mcp_server.format import age, event_detail, event_subject
from relaybay.policy import PRESETS
from relaybay.security import (
    COOKIE_NAME,
    CSRF_FIELD,
    csrf_token,
    login_url,
    port_cookie,
    safe_next,
    same_origin,
    same_secret,
    session_cookie_value,
    token_id,
)
from relaybay.service import HTTP_URL_RE, Inbox, Service, TaskDetail, has_hidden_chars
from relaybay.web.markdown import render_document, render_markdown
from relaybay.web.sse import event_stream

logger = logging.getLogger("relaybay")
TEMPLATES_DIR = Path(__file__).parent / "templates"
LOGIN_CSRF_COOKIE = "relaybay_login_csrf"
LOGIN_ERROR_COOKIE = "relaybay_login_error"
# The outcome of a full-page form POST, shown once by the GET it redirects to.
FLASH_COOKIE = "relaybay_flash"
FLASH_TEXT_MAX = 600
INVALID_TOKEN = (
    "That token is not valid for this server. Run 'relaybay token' with the same --home as"
    " 'relaybay serve'."
)
DOCS_URL = "https://github.com/Codenator81/relaybay#readme"
STATIC_DIR = Path(__file__).parent / "static"
DONE_COLUMN_LIMIT = 200
SEARCH_MAX = 200
EDITABLE_FIELDS = (
    "title",
    "stage",
    "waiting_on",
    "next_step",
    "branch",
    "description",
    "progress",
    "tracker_ref",
    "tracker_name",
    "tracker_url",
    "tracker_logged",
    "size",
    "area",
    "deploy_notes",
    "deploy_done",
    "cancelled",
)
TASK_PAGE_REPORTS = 10
SAVE_CONFLICT = (
    "Someone else changed this task while you were editing. Your edits are kept below; Save"
    " again to overwrite their change, or reload to discard your edits."
)
COOKIE_MAX_AGE = 60 * 60 * 24 * 365


def cookie_name(request: Request, name: str) -> str:
    return port_cookie(name, request.headers.get("host"))


ACTIVITY_PAGE = 50
AUDIT_PAGE = 50
MESSAGES_PAGE = 50
AUDIT_DAYS = (1, 7, 30, 90, 0)
TIMELOG_COLOURS = 8  # .tl-c0 ... .tl-c7 in app.css; labels are grey
BOARD_REMOVED = "removed on the board"  # the reason a board delete of a time mark records
EVENT_ID_MAX = 2**63 - 1  # the largest integer SQLite binds
EVENT_KINDS = (
    "project.created",
    "project.updated",
    "project.deleted",
    "project.pulse_set",
    "task.created",
    "task.updated",
    "task.stage_changed",
    "task.reordered",
    "task.session_bound",
    "task.session_unbound",
    "task.tracker_unlogged",
    "task.archived",
    "task.unarchived",
    "task.purged",
    "timelog.marked",
    "timelog.fixed",
    "timelog.removed",
    "worklog.added",
    "report.added",
    "decision.added",
    "session.seen",
    "session.status_changed",
    "session.alias_added",
    "comment.added",
    "comment.delivered",
    "comment.read",
    "message.sent",
    "message.delivered",
    "message.read",
    "message.loop_stopped",
    "message.loop_dismissed",
    "environment.created",
    "environment.updated",
    "environment.deleted",
    "environment.access_added",
    "environment.access_updated",
    "environment.access_removed",
    "environment.proposed",
    "environment.proposal_accepted",
    "environment.proposal_rejected",
    "policy.updated",
    "policy.proposed",
    "policy.proposal_accepted",
    "policy.proposal_rejected",
    "policy.proposal_reopened",
    "live.action",
    "review.step_added",
    "review.step_updated",
    "review.step_removed",
    "review.step_accepted",
    "review.step_rejected",
    "plan.set",
    "plan.step_added",
    "plan.step_moved",
    "plan.step_updated",
    "plan.accepted",
    "plan.acceptance_delivered",
    "session.todo_updated",
    "session.message",
    "session.launched",
    "session.surface_set",
    "session.terminal_opened",
    "session.no_live_on",
    "session.no_live_off",
    "attachment.added",
    "attachment.updated",
    "attachment.removed",
    "annotation.added",
    "annotation.updated",
    "annotation.removed",
    "annotation.replied",
    "document.updated",
    "document.deleted",
    "memory.added",
    "memory.updated",
    "block.updated",
    "rules.updated",
    "rules.proposed",
    "rules.proposal_accepted",
    "rules.proposal_rejected",
    "rules.notice_read",
    "filter.saved",
    "filter.deleted",
    "intake.received",
    "intake.tied",
    "intake.answer_received",
    "intake.answer_cleared",
    "intake.wake",
    "intake.forwarded",
    "intake.proposed",
    "intake.dismissed",
    "intake.source_trusted",
    "intake.source_untrusted",
    "backlog.added",
    "backlog.updated",
    "backlog.planned",
    "brake.set",
    "brake.released",
    "budget.set",
    "budget.removed",
    "budget.warned",
    "budget.exceeded",
    "concurrency.over",
    "inbox.worktrees_seen",
    "run.started",
    "run.turn_started",
    "run.turn_queued",
    "run.turn_ended",
    "run.stopped",
    "run.ended",
    "run.lost",
    "run.opened_in_desktop",
    "run.returned",
    "run.terminal_opened",
    "run.terminal_closed",
    "run.settings_changed",
    "run.waiting",
    "run.start_anyway",
    "run.worktree_removed",
    "run.worktree_kept",
    "run.secret_seen",
    "run.touched_live",
    "run.traces_deleted",
    "run.events_expired",
    "run.defaults_set",
    "question.asked",
    "question.answered",
    "question.defaulted",
    "question.delivered",
    "question.withdrawn",
    "question.overdue",
    "approval.requested",
    "approval.decided",
    "approval.used",
    "approval.released",
    "approval.expired",
    "settings.run_login_any",
    "settings.run_limits",
    "settings.terminal_enabled",
    "profile.created",
    "profile.updated",
    "profile.deleted",
    "profile.reset",
    "settings.coordinator",
    "coordinator.started",
    "coordinator.new_session",
    "coordinator.stopped",
    "coordinator.ended",
    "coordinator.woken",
    "coordinator.compacting",
    "schedule.created",
    "schedule.updated",
    "schedule.deleted",
    "schedule.fired",
    "schedule.missed",
    "schedule.skipped",
    "schedule.ended",
)
CSRF_HEADER = "x-relaybay-csrf"
ANNOTATION_JSON_MAX = 256 * 1024  # a pen line of the most points fits
BOARD_ONLY = (
    "Settings and the policy change only from the board in a browser; agents propose policy"
    " changes with policy_propose."
)
JOURNAL_LIMIT = 20
DOCS_DECISIONS = 200
DOC_NEW_FIELDS = ("doc", "title", "kind", "source_url", "source_path", "body", "reason")


def doc_toc_rows(text: str) -> list[IndexedSection]:
    """The section index of a text the database does not index (an older version)."""
    return doc_index.build(text)[0]


def doc_toc(rows: list[IndexedSection]) -> list[tuple[IndexedSection, list[IndexedSection]]]:
    """The table of contents folded to two levels: each heading of level 1 or 2 with the deeper
    headings under it."""
    out: list[tuple[IndexedSection, list[IndexedSection]]] = []
    for r in rows:
        if r.level == 0:
            continue
        if r.level <= 2 or not out:
            out.append((r, []))
        else:
            out[-1][1].append(r)
    return out


# Hook status changes arrive every few seconds per working session: the Activity feed shows
# them only when the kind filter asks for them.
QUIET_KINDS = ("session.status_changed",)


BACKLOG_ROWS = 500
BACKLOG_STATUSES = ("new", "later", "planned", "done", "declined")
USAGE_ROWS = 500


def static_versions(folder: Path = STATIC_DIR) -> dict[str, str]:
    """A short content hash per static file: `?v=<hash>` makes a browser fetch a changed file
    instead of reusing its cached copy after an upgrade."""
    return {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:12]
        for f in folder.iterdir()
        if f.is_file()
    }


def utcnow() -> datetime:
    return datetime.now(UTC)


def http_url(value: str | None) -> str | None:
    """`value` when it is an http(s) link, else None. Writes validate it already; this keeps a
    hand-edited database from turning into a `javascript:` link."""
    if not value or has_hidden_chars(value):
        return None
    return value if HTTP_URL_RE.fullmatch(value) else None


def build_router(
    service: Service, settings: Settings, token: str, read_token: str | None = None
) -> APIRouter:
    router = APIRouter()
    templates = Jinja2Templates(directory=TEMPLATES_DIR)
    env = templates.env
    env.globals.update(
        stages=STAGES,
        label=settings.label,
        report_label=settings.report_label,
        report_hint=settings.report_hint,
        csrf_field=CSRF_FIELD,
        csrf_token=csrf_token(token),
        require_tracker_log=settings.require_tracker_log,
        done_window_days=settings.done_window_days,
        comment_max=COMMENT_MAX,
        annotation_colours=COLOURS,
        annotation_body_max=ANNOTATION_BODY_MAX,
        plan_draft_hours=service.plan_draft_hours,
        card_state=service.card_state,
    )
    versions = static_versions()

    def static_url(name: str) -> str:
        return f"/static/{name}?v={versions[name]}"

    env.globals["static_url"] = static_url
    env.globals["task_archived"] = lambda t: is_archived(
        t, utcnow(), settings.done_window_days, service.tracker_log_required(t)
    )
    env.globals["tracker_log_required"] = service.tracker_log_required
    env.globals["approval_no_button"] = arules.no_button
    env.globals["pulse_text"] = lambda pulse: digests.pulse_line(pulse, utcnow())
    env.filters["age"] = age
    env.filters["hm"] = timelog.hm
    env.filters["hm_minutes"] = timelog.hm_minutes
    env.filters["tl_clock"] = lambda moment: timelog.clock(moment, service.timelog_tz)
    env.filters["markdown"] = render_markdown
    env.filters["shown_author"] = shown_author
    env.filters["document"] = render_document
    env.filters["chars"] = doc_index.chars_label
    env.filters["http_url"] = http_url
    env.filters["vscode_url"] = vscode_url
    env.filters["event_detail"] = event_detail
    env.filters["event_subject"] = event_subject
    env.filters["tojson_compact"] = lambda value: json.dumps(value, ensure_ascii=False)

    def render(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(request, name, context, status_code=status)

    def flash_redirect(request: Request, url: str, **flash: Any) -> RedirectResponse:
        """POST → 303 → GET: a refresh after saving does not resend the form. `flash`
        (message, error, checks) rides along in a short-lived cookie the GET shows once."""
        response = RedirectResponse(url, status_code=303)
        data = {k: v for k, v in flash.items() if v}
        for key in ("message", "error"):
            if key in data:
                data[key] = str(data[key])[:FLASH_TEXT_MAX]
        if data:
            value = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
            response.set_cookie(
                cookie_name(request, FLASH_COOKIE),
                value,
                max_age=60,
                httponly=True,
                samesite="strict",
                secure=request.url.scheme == "https",
            )
        return response

    def take_flash(request: Request) -> dict[str, Any]:
        raw = request.cookies.get(cookie_name(request, FLASH_COOKIE))
        if not raw:
            return {}
        try:
            data = json.loads(base64.urlsafe_b64decode(raw.encode()))
        except (binascii.Error, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def shown_once(request: Request, response: Response) -> Response:
        name = cookie_name(request, FLASH_COOKIE)
        if name in request.cookies:
            response.delete_cookie(name)
        return response

    async def inbox() -> Inbox:
        return await service.inbox(
            settings.owner_names,
            require_tracker_log=settings.require_tracker_log,
        )

    async def saved_filters_by_project() -> dict[str, list[Any]]:
        found: dict[str, list[Any]] = {}
        for item in await service.saved_filters():
            found.setdefault(item.project_slug, []).append(item)
        return found

    async def page(
        request: Request,
        name: str,
        active: str,
        nav_project: str | None = None,
        **context: Any,
    ) -> HTMLResponse:
        """A full page with the sidebar: `active` names the highlighted item (`inbox`,
        `boards`, `activity`, `audit`, `settings`, `sessions`;
        `board`,
        `sessions`,
        `project_settings` or
        `docs` with `project`)."""
        nav = {
            "active": active,
            "project": nav_project,
            "projects": [item.project for item in await service.list_projects()],
            "inbox_count": (await inbox()).badge,
            "saved_filters": await saved_filters_by_project(),
            "backlog_counts": await service.backlog_counts(),
            "filter_active": bool(context.get("filter_query")),
            "path": request.url.path,
        }
        return render(request, name, nav=nav, **context)

    async def board_context(
        slug: str,
        archived: bool = False,
        q: str = "",
        stage: str = "",
        waiting_on: str = "",
        session: str = "",
        area: list[str] | None = None,
    ) -> dict[str, Any]:
        """Columns of the board. Archived done tasks are never in the done column with `archived`
        set: they make the Archive column (`archive`, newest archived first). Without it they are
        left out unless a search `q` (matched against key and title) is given; a search covers
        the archive too and shows its hits in done. `stage`, `area`, `waiting_on` and `session`
        narrow the tasks like `task_list` does, the Archive column too. `area` is one URL value
        per name (any of them); a value is never split on commas."""
        project = await service.get_project(slug)
        waiting_on = waiting_on.strip()[:SEARCH_MAX]
        session = session.strip()[:SEARCH_MAX]
        names: dict[str, str] = {}
        for value in area or []:
            if name := " ".join(value.split())[:SEARCH_MAX]:
                names.setdefault(name.casefold(), name)
        areas = list(names.values())
        filter_error = None
        try:
            stage = parse_stage(stage).value if stage.strip() else ""
            tasks = await service.list_tasks(
                project=project.slug,
                stage=stage or None,
                waiting_on=waiting_on or None,
                session=session or None,
                area=areas or None,
                include_done=True,
                by_rank=True,
            )
        except ValidationError as exc:
            # A hand-typed URL still shows the board, with the reason, not a bare 400.
            filter_error = f"Filter ignored: {exc}"
            stage = waiting_on = session = ""
            areas = []
            tasks = await service.list_tasks(project=project.slug, include_done=True, by_rank=True)
        q = q.strip()[:SEARCH_MAX]
        needle = q.casefold()
        now = utcnow()
        by_stage: dict[str, list[Task]] = {s.value: [] for s in STAGES}
        archive: list[Task] = []
        hidden_archived = 0
        tracked = await service.tracker_projects() if settings.require_tracker_log else set()
        for task in tasks:
            if needle and needle not in task.key.casefold() and needle not in task.title.casefold():
                continue
            if is_archived(task, now, settings.done_window_days, task.project_id in tracked):
                if archived:
                    archive.append(task)
                    continue
                if not needle:
                    hidden_archived += 1
                    continue
            by_stage[task.stage.value].append(task)
        done_more = max(0, len(by_stage[Stage.DONE]) - DONE_COLUMN_LIMIT)
        by_stage[Stage.DONE] = by_stage[Stage.DONE][:DONE_COLUMN_LIMIT]
        archive.sort(key=lambda t: archived_since(t, settings.done_window_days), reverse=True)
        archive_more = max(0, len(archive) - DONE_COLUMN_LIMIT)
        archive = archive[:DONE_COLUMN_LIMIT]
        query = {
            "stage": stage,
            "area": areas,
            "waiting_on": waiting_on,
            "session": session,
            "q": q,
        }
        filter_query = {name: value for name, value in query.items() if value}
        # A saved filter's URL is exactly filter_query: the same order, so the sidebar can match.
        view = {**filter_query, "archived": "1" if archived else ""}
        page_qs = {
            n: urlencode(
                {k: v for k, v in {**view, "page": str(n) if n > 1 else ""}.items() if v},
                doseq=True,
            )
            for n in range(1, len(BOARD_PAGES) + 1)
        }
        shown = [t for column in by_stage.values() for t in column] + archive
        return {
            "board_pages": BOARD_PAGES,
            "page_qs": page_qs,
            "project": project,
            "columns": by_stage,
            "archive": archive,
            "archive_more": archive_more,
            "code": await service.task_codes(project.id, shown),
            "times": await service.task_times(project.id, shown),
            "blockers": await service.active_blockers(project.id),
            "merge_order": await service.merge_order(project),
            "archived": archived,
            "q": q,
            "stage_filter": stage,
            "area_filter": areas,
            "areas": (await service.project_areas(project.slug))[1],
            "waiting_filter": waiting_on,
            "session_filter": session,
            "filter_query": filter_query,
            "filter_error": filter_error,
            "view_qs": urlencode({k: v for k, v in view.items() if v}, doseq=True),
            "archived_qs": urlencode(
                {k: v for k, v in {**view, "archived": "1"}.items() if v}, doseq=True
            ),
            "hidden_archived": hidden_archived,
            "done_more": done_more,
            "done_window_days": settings.done_window_days,
        }

    async def form_areas(slug: str) -> list[ProjectArea]:
        """The project's areas as the task form's chips."""
        return (await service.project_areas(slug))[1]

    async def find_task(slug: str, key: str) -> Task:
        task = await service.get_task(key)
        if task.project_slug != slug:
            raise NotFoundError(f"Task {key!r} not found in {slug!r}.")
        return task

    async def card_detail(key: str) -> TaskDetail:
        """The task's detail as the session card renders it, its questions and approvals in it:
        the card leaves out a block with nothing in it. Read first, so the expiry they run is
        already in the task's open counts."""
        task = await service.get_task(key)
        questions = await service.card_questions(task)
        approvals = await service.card_approvals(task)
        detail = await service.task_detail(task.key, reports=TASK_PAGE_REPORTS)
        detail.questions, detail.approvals = questions, approvals
        return detail

    @router.get("/healthz")
    async def healthz() -> dict[str, str | None]:
        return {
            "status": "ok",
            "version": __version__,
            "token_id": token_id(token),
            # null: no read-only token issued, or issued after this server started.
            "read_token_id": token_id(read_token) if read_token is not None else None,
            # What config.toml says, for `relaybay doctor`; accepted versions may differ.
            "rules_hash": service.config_rules.hash,
        }

    def signed_in(request: Request, next_path: str) -> Response:
        response = RedirectResponse(safe_next(next_path), status_code=303)
        response.set_cookie(
            cookie_name(request, COOKIE_NAME),
            session_cookie_value(token),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        response.delete_cookie(cookie_name(request, LOGIN_CSRF_COOKIE))
        return response

    def login_form(request: Request, next_path: str, error: str = "", status: int = 200):
        # Double-submit CSRF: a random value in a SameSite=Strict cookie and in the form.
        nonce = secrets.token_urlsafe(16)
        response = render(
            request,
            "login.html",
            status=status,
            next_path=safe_next(next_path),
            login_csrf=nonce,
            error=error,
            docs_url=DOCS_URL,
        )
        response.set_cookie(
            cookie_name(request, LOGIN_CSRF_COOKIE),
            nonce,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    @router.get("/login")
    async def login(
        request: Request,
        token_param: Annotated[str, Query(alias="token")] = "",
        next_path: Annotated[str, Query(alias="next")] = "/",
    ):
        if same_secret(token_param, token):
            return signed_in(request, next_path)
        if token_param:
            # Never leave a token in the address bar or history: redirect and flash the error.
            response = RedirectResponse(login_url(next_path), status_code=303)
            response.set_cookie(
                cookie_name(request, LOGIN_ERROR_COOKIE),
                "invalid",
                max_age=60,
                httponly=True,
                samesite="strict",
            )
            return response
        error_cookie = cookie_name(request, LOGIN_ERROR_COOKIE)
        if request.cookies.get(error_cookie):
            response = login_form(request, next_path, INVALID_TOKEN, status=401)
            response.delete_cookie(error_cookie)
            return response
        return login_form(request, next_path)

    @router.post("/login")
    async def login_submit(
        request: Request,
        token_field: Annotated[str, Form(alias="token")] = "",
        next_path: Annotated[str, Form(alias="next")] = "/",
        nonce: Annotated[str, Form(alias="login_csrf")] = "",
    ):
        cookie = request.cookies.get(cookie_name(request, LOGIN_CSRF_COOKIE))
        if not same_origin(request.headers) or not nonce or not same_secret(cookie, nonce):
            return login_form(request, next_path, "The form expired. Please try again.", 403)
        if not same_secret(token_field.strip(), token):
            return login_form(request, next_path, INVALID_TOKEN, status=401)
        return signed_in(request, next_path)

    async def project_time(projects: list[Any]) -> dict[int, timelog.CardTime]:
        return await service.project_times([s.project.id for s in projects])

    @router.get("/", response_class=HTMLResponse)
    async def projects_page(request: Request, archived: bool = False, day: str = ""):
        # Read the event id before the data: an event committed in between is then replayed
        # by the SSE stream instead of being skipped.
        last_event_id = await service.last_event_id()
        flash = take_flash(request)
        response = await page(
            request,
            "projects.html",
            "boards",
            projects=(projects := await service.projects_by_activity()),
            ptimes=await project_time(projects),
            day=day,
            **await daylog_context(day),
            pulses=await service.pulses(),
            archived_projects=await service.archived_projects(),
            show_archived=archived,
            message=flash.get("message"),
            last_event_id=last_event_id,
        )
        return shown_once(request, response)

    @router.get("/fragments/projects", response_class=HTMLResponse)
    async def projects_fragment(request: Request):
        return render(
            request,
            "_projects.html",
            projects=(projects := await service.projects_by_activity()),
            ptimes=await project_time(projects),
            pulses=await service.pulses(),
            archived_projects=await service.archived_projects(),
        )

    @router.get("/p/{slug}", response_class=HTMLResponse)
    async def board_page(
        request: Request,
        slug: str,
        task: str | None = None,
        archived: bool = False,
        q: str = "",
        stage: str = "",
        waiting_on: str = "",
        session: str = "",
        area: Annotated[list[str] | None, Query()] = None,
        page_number: Annotated[str, Query(alias="page")] = "",
        tab: str = "",
    ):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        flash = take_flash(request)
        context = await board_context(slug, archived, q, stage, waiting_on, session, area)
        chosen = context["stage_filter"]
        first_busy = chosen or next((s for s in STAGES if context["columns"][s]), Stage.PLAN)
        # Without an explicit page, a stage filter opens the page its column is on.
        default_page = next((n for n, page in enumerate(BOARD_PAGES, 1) if chosen in page), 1)
        board_page = int(page_number) if page_number.isdigit() else default_page
        board_page = min(max(board_page, 1), len(BOARD_PAGES))
        # `?task=<key>` is the URL of the open task dialog: render it so the page opens with it.
        dialog = (
            await dialog_context(slug, task, tab)
            if task
            else {"waiting_values": await service.waiting_on_values()}
        )
        response = await page(
            request,
            "board.html",
            "board",
            context["project"].slug,
            **context,
            **dialog,
            active_stage=first_busy,
            board_page=board_page,
            saved_filters=await service.saved_filters(context["project"].slug),
            message=flash.get("message"),
            error=flash.get("error") or context["filter_error"],
            last_event_id=last_event_id,
        )
        return shown_once(request, response)

    @router.post("/p/{slug}/filters")
    async def save_filter(
        request: Request,
        slug: str,
        name: Annotated[str, Form()] = "",
        stage: Annotated[str, Form()] = "",
        waiting_on: Annotated[str, Form()] = "",
        session: Annotated[str, Form()] = "",
        q: Annotated[str, Form()] = "",
        area: Annotated[list[str] | None, Form()] = None,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        board_only(request, csrf)
        given: dict[str, Any] = {
            "stage": stage,
            "area": [a for a in area or [] if a.strip()],
            "waiting_on": waiting_on,
            "session": session,
            "q": q,
        }
        back = f"/p/{slug}?{urlencode({k: v for k, v in given.items() if v}, doseq=True)}"
        try:
            saved = await service.save_filter(slug, name, **given, actor="owner")
        except NotFoundError:
            raise
        except DomainError as exc:
            return flash_redirect(request, back, error=str(exc))
        return flash_redirect(request, back, message=f"Saved the filter {saved.name}.")

    @router.post("/p/{slug}/filters/{filter_id}/delete")
    async def delete_filter(
        request: Request,
        slug: str,
        filter_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        board_only(request, csrf)
        await service.delete_filter(slug, filter_id, actor="owner")
        return flash_redirect(request, f"/p/{slug}", message="Saved filter deleted.")

    @router.get("/switcher")
    async def switcher(q: str = "") -> JSONResponse:
        items = [asdict(item) for item in await service.switcher(q)]
        return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})

    @router.get("/update")
    async def update_status() -> JSONResponse:
        """The last update check of this server (signed in: the board cookie or the token)."""
        notice = service.update_notice()
        data = service.update.as_dict() | {"command": notice.command if notice else None}
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @router.get("/t/{key}", response_class=HTMLResponse)
    async def task_page(request: Request, key: str):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        detail = await card_detail(key)
        return await page(
            request,
            "task.html",
            "board",
            detail.task.project_slug,
            detail=detail,
            last_event_id=last_event_id,
        )

    async def project_rows() -> list[Any]:
        return [item.project for item in await service.list_projects()]

    @router.get("/inbox", response_class=HTMLResponse)
    async def inbox_page(request: Request):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        flash = take_flash(request)
        response = await page(
            request,
            "inbox.html",
            "inbox",
            inbox=await inbox(),
            message=flash.get("message"),
            error=flash.get("error"),
            last_event_id=last_event_id,
        )
        return shown_once(request, response)

    @router.get("/fragments/inbox", response_class=HTMLResponse)
    async def inbox_fragment(request: Request):
        return render(request, "_inbox.html", inbox=await inbox())

    @router.get("/fragments/inbox-badge", response_class=HTMLResponse)
    async def inbox_badge(request: Request):
        return render(request, "_inbox_badge.html", count=(await inbox()).badge)

    @router.get("/sessions", response_class=HTMLResponse)
    async def all_sessions_page(request: Request):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        flash = take_flash(request)
        response = await page(
            request,
            "sessions.html",
            "sessions",
            sessions_project=None,
            rows=await service.list_sessions(),
            last_event_id=last_event_id,
            message=flash.get("message"),
            error=flash.get("error"),
        )
        return shown_once(request, response)

    @router.get("/p/{slug}/sessions", response_class=HTMLResponse)
    async def sessions_page(request: Request, slug: str):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        project = await service.get_project(slug)
        flash = take_flash(request)
        response = await page(
            request,
            "sessions.html",
            "sessions",
            project.slug,
            sessions_project=project,
            rows=await service.list_sessions(project.slug),
            last_event_id=last_event_id,
            message=flash.get("message"),
            error=flash.get("error"),
        )
        return shown_once(request, response)

    @router.get("/fragments/sessions", response_class=HTMLResponse)
    async def sessions_fragment(request: Request, project: str = ""):
        sessions_project = await service.get_project(project) if project else None
        rows = await service.list_sessions(sessions_project.slug if sessions_project else None)
        return render(request, "_sessions.html", sessions_project=sessions_project, rows=rows)

    @router.post("/sessions/{session_id}/no-live")
    async def session_no_live(
        request: Request,
        session_id: int,
        on: Annotated[bool, Form()] = True,
        back: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        async def write() -> str:
            saved = await service.set_session_no_live(session_id, on, actor="owner")
            if on and saved.cc_session_id is None:
                return (
                    f"Live is off for {saved.name}, but it is not linked to hooks yet: this"
                    " applies once it is linked."
                )
            if on:
                return f"Live is off for {saved.name}: any touch of a live stand is denied."
            return f"Live is back for {saved.name}: its level on each stand applies again."

        return await board_write(request, csrf, write, back_to(back, "/sessions"))

    @router.post("/sessions/{session_id}/open-terminal")
    async def session_open_terminal(
        request: Request,
        session_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> PlainTextResponse:
        """The card's Open, In terminal, for an ended session: a new terminal window on this machine
        runs `claude --resume`. Only the session's id comes in; everything else is read from
        the database. A refusal is a 409 with the reason the card shows."""
        board_only(request, csrf)
        if not from_this_machine(request):
            # A published name is refused even on this machine: a tunnel here forwards a phone's
            # request from 127.0.0.1 with that Host.
            return PlainTextResponse(
                "A terminal opens only on the machine relaybay runs on: open the board there at"
                f" http://127.0.0.1:{settings.port}.",
                status_code=409,
            )
        try:
            session = await service.open_terminal(session_id, actor="owner")
        except ConflictError as exc:
            return PlainTextResponse(str(exc), status_code=409)
        return PlainTextResponse(f"A terminal resumes {session.name}.")

    async def audit_context(
        project: str,
        environment: str,
        session: str,
        decision: str,
        days: int,
        changes: bool,
        before: int | None,
        after: int | None,
    ) -> dict[str, Any]:
        if session and not (session.isascii() and session.isdigit() and len(session) <= 18):
            raise ValidationError("session must be a session's number.")
        if before is not None:
            before = max(-EVENT_ID_MAX, min(before, EVENT_ID_MAX))
        if after is not None:
            after = max(-EVENT_ID_MAX, min(after, EVENT_ID_MAX))
        filters: dict[str, Any] = {
            "project": project,
            "environment": environment,
            "session": session,
            "decision": decision,
            "changes": 1 if changes else "",
        }
        # A live refetch (`after`) takes everything new at once; a page stops at AUDIT_PAGE.
        limit = AUDIT_PAGE * 4 if after is not None else AUDIT_PAGE
        items = await service.audit(
            project=project or None,
            environment=environment or None,
            session_ids=[int(session)] if session else None,
            decision=decision or None,
            days=days,
            changes=changes,
            before_id=before,
            after_id=after,
            limit=limit + 1,
        )
        more = after is None and len(items) > limit
        items = items[:limit]
        kept = {k: v for k, v in filters.items() if v}
        kept["days"] = days  # 0 (all of it) is a choice, and the default is not 0
        more_qs = urlencode({**kept, "before": items[-1].id}) if more else ""
        return {"events": items, "more_qs": more_qs, "filters_qs": urlencode(kept)}

    @router.get("/audit", response_class=HTMLResponse)
    async def audit_page(
        request: Request,
        project: str = "",
        environment: str = "",
        session: str = "",
        decision: str = "",
        days: int = 7,
        changes: bool = False,
        before: int | None = None,
    ):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        project = project.strip().lower()
        context = await audit_context(
            project, environment, session, decision, days, changes, before, None
        )
        return await page(
            request,
            "audit.html",
            "audit",
            **context,
            project_filter=project,
            environment_filter=environment,
            session_filter=session,
            decision_filter=decision,
            days_filter=days,
            changes_filter=changes,
            days_choices=AUDIT_DAYS,
            decisions=guard.DECISION_ORDER,
            environment_names=await service.environment_names(),
            session_rows=await service.list_sessions(),
            paged=before is not None,
            last_event_id=last_event_id,
        )

    @router.get("/fragments/audit", response_class=HTMLResponse)
    async def audit_fragment(
        request: Request,
        project: str = "",
        environment: str = "",
        session: str = "",
        decision: str = "",
        days: int = 7,
        changes: bool = False,
        before: int | None = None,
        after: int | None = None,
    ):
        context = await audit_context(
            project.strip().lower(), environment, session, decision, days, changes, before, after
        )
        return render(request, "_audit_rows.html", **context)

    async def activity_context(
        project: str, kind: str, before: int | None, after: int | None
    ) -> dict[str, Any]:
        if kind and kind not in EVENT_KINDS:
            raise HTTPException(status_code=400, detail=f"Unknown event kind {kind!r}.")
        filters = {"project": project, "kind": kind}
        # A live refetch (`after`) takes everything new at once; a page stops at ACTIVITY_PAGE.
        limit = ACTIVITY_PAGE * 4 if after is not None else ACTIVITY_PAGE
        items = await service.activity(
            project=project or None,
            kind=kind or None,
            before_id=before,
            after_id=after,
            exclude_kinds=() if kind else QUIET_KINDS,
            limit=limit + 1,
        )
        more = after is None and len(items) > limit
        items = items[:limit]
        more_qs = ""
        if more:
            more_qs = urlencode({k: v for k, v in {**filters, "before": items[-1].id}.items() if v})
        return {
            "events": items,
            "more_qs": more_qs,
            "filters_qs": urlencode({k: v for k, v in filters.items() if v}),
        }

    @router.get("/activity", response_class=HTMLResponse)
    async def activity_page(
        request: Request, project: str = "", kind: str = "", before: int | None = None
    ):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        project = project.strip().lower()
        if project:
            await service.get_project(project)  # an unknown project is a 404
        context = await activity_context(project, kind, before, None)
        return await page(
            request,
            "activity.html",
            "activity",
            **context,
            project_filter=project,
            kind_filter=kind,
            kinds=EVENT_KINDS,
            paged=before is not None,
            journal=await service.live_journal(project or None, JOURNAL_LIMIT),
            last_event_id=last_event_id,
        )

    @router.get("/fragments/journal", response_class=HTMLResponse)
    async def journal_fragment(request: Request, project: str = ""):
        project = project.strip().lower()
        journal = await service.live_journal(project or None, JOURNAL_LIMIT)
        return render(request, "_journal.html", journal=journal, project_filter=project)

    @router.get("/fragments/activity", response_class=HTMLResponse)
    async def activity_fragment(
        request: Request,
        project: str = "",
        kind: str = "",
        before: int | None = None,
        after: int | None = None,
    ):
        context = await activity_context(project.strip().lower(), kind, before, after)
        return render(request, "_activity_rows.html", **context)

    # Before /p/{slug}/col/{stage}: the Archive column is not a stage.
    @router.get("/p/{slug}/col/archive", response_class=HTMLResponse)
    async def archive_column_fragment(
        request: Request,
        slug: str,
        q: str = "",
        stage_filter: Annotated[str, Query(alias="stage")] = "",
        waiting_on: str = "",
        session: str = "",
        area: Annotated[list[str] | None, Query()] = None,
    ):
        context = await board_context(slug, True, q, stage_filter, waiting_on, session, area)
        return render(request, "_archive_column.html", **context)

    @router.get("/p/{slug}/col/{stage}", response_class=HTMLResponse)
    async def column_fragment(
        request: Request,
        slug: str,
        stage: Stage,
        archived: bool = False,
        q: str = "",
        stage_filter: Annotated[str, Query(alias="stage")] = "",
        waiting_on: str = "",
        session: str = "",
        area: Annotated[list[str] | None, Query()] = None,
    ):
        context = await board_context(slug, archived, q, stage_filter, waiting_on, session, area)
        return render(
            request, "_column.html", **context, stage=stage, tasks=context["columns"][stage]
        )

    @router.get("/p/{slug}/t/{key}/card", response_class=HTMLResponse)
    async def card_fragment(request: Request, slug: str, key: str):
        task = await find_task(slug, key)
        code = {task.id: await service.task_code(task)}
        blocked_by, _ = await service.task_blocks(task)
        blockers = {task.id: [b for b in blocked_by if b.active]}
        times = await service.task_times(task.project_id, [task])
        return render(
            request,
            "_card.html",
            t=task,
            slug=slug,
            code=code,
            blockers=blockers,
            times=times,
        )

    # --- the day time log (design 0028) -----------------------------------------------------

    async def daylog_context(day: str = "", error: str | None = None) -> dict[str, Any]:
        """The `/` day panel: the day's spans as a strip, its totals and marks, the nav."""
        try:
            on = service.log_day(day or None)
        except ValidationError as exc:
            on, error = service.today(), error or str(exc)
        today = service.today()
        if on > today:
            on = today
        log = await service.day_log(on)
        # One rule for every project, a purged one included: a stable colour from the slug.
        colours = {
            p: zlib.crc32(p.encode()) % TIMELOG_COLOURS
            for p in {seg.project for seg in log.segments} | {p for p, _ in log.by_project}
            if p
        }
        return {
            "log": log,
            "strip": timelog.strip(log, service.timelog_tz),
            "colours": colours,
            "prev_day": (on - timedelta(days=1)).isoformat(),
            "next_day": (on + timedelta(days=1)).isoformat() if on < today else None,
            "is_today": on == today,
            "tz": service.timelog_tz,
            "timelog_error": error,
        }

    @router.get("/fragments/daylog", response_class=HTMLResponse)
    async def daylog_fragment(request: Request, day: str = ""):
        return render(request, "_daylog.html", **await daylog_context(day))

    async def daylog_answer(
        request: Request, day: str, write: Callable[[], Awaitable[Any]]
    ) -> Response:
        """A write of the day panel: the panel again for htmx (a refusal shown in it), else
        back to `/` on that day (a refusal is the plain-text answer of every board write)."""
        htmx = "hx-request" in request.headers
        error = None
        try:
            await write()
        except DomainError as exc:
            if not htmx:
                raise
            error = str(exc)
        if not htmx:
            return RedirectResponse(f"/?{urlencode({'day': day})}" if day else "/", status_code=303)
        return render(request, "_daylog.html", **await daylog_context(day, error))

    @router.post("/timelog")
    async def add_time_mark(
        request: Request,
        kind: Annotated[str, Form()] = "",
        target: Annotated[str, Form()] = "card",
        what: Annotated[str, Form()] = "",
        at: Annotated[str, Form()] = "",
        day: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        """The day panel's form and its Pause button: a card or a label as the owner chose it
        (never guessed from the text); the time is on the panel's day, optional only today."""
        board_only(request, csrf)

        async def write() -> None:
            on = service.log_day(day or None)
            if not at.strip() and on != service.today():
                raise ValidationError(f"A mark on {on.isoformat()} needs its time (HH:MM).")
            text = what.strip() or None
            card = target == "card" and kind != timelog.PAUSE
            await service.mark_time(
                kind,
                task=text if card else None,
                label=None if card else text,
                at=at.strip() or None,
                day=on,
                actor="board",
            )

        return await daylog_answer(request, day, write)

    @router.post("/timelog/{mark_id}/delete")
    async def delete_time_mark(
        request: Request,
        mark_id: int,
        day: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        board_only(request, csrf)

        async def write() -> None:
            await service.fix_time_mark(mark_id, BOARD_REMOVED, delete=True, actor="board")

        return await daylog_answer(request, day, write)

    @router.post("/p/{slug}/t/{key}/timelog")
    async def task_time_mark(
        request: Request,
        slug: str,
        key: str,
        kind: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        """The task view's "Working on this now" (kind now) and "Pause"."""
        board_only(request, csrf)
        task = await find_task(slug, key)
        htmx = "hx-request" in request.headers
        error = None
        try:
            if kind == timelog.PAUSE:
                running = await service.running_mark()
                if running is None or running.task_id != task.id:
                    what = f"{running.target} is running" if running else "nothing is running"
                    raise ValidationError(f"Not paused: {what}, not {task.key}. Nothing changed.")
                await service.mark_time(timelog.PAUSE, actor="board")
            else:
                await service.mark_time(timelog.NOW, task=task.key, actor="board")
        except DomainError as exc:
            if not htmx:
                raise
            error = str(exc)
        if not htmx:
            return RedirectResponse(f"/t/{task.key}", status_code=303)
        detail = await card_detail(task.key)
        return render(request, "_task_view.html", detail=detail, error=error)

    @router.post("/p/{slug}/t/{key}/move")
    async def move_card(
        request: Request,
        slug: str,
        key: str,
        stage: Annotated[str, Form()] = "",
        before: Annotated[str, Form()] = "",
        after: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> JSONResponse:
        """A card dragged or moved from its menu (board.js). The answer is JSON for the script;
        a refusal is the plain-text error of every board write."""
        board_only(request, csrf)
        task = await find_task(slug, key)
        saved = await service.move_task(
            task.key,
            stage=stage.strip() or None,
            before=before.strip() or None,
            after=after.strip() or None,
            actor="board",
        )
        return JSONResponse({"stage": saved.task.stage.value, "warnings": saved.warnings})

    async def dialog_context(slug: str, key: str, tab: str = "") -> dict[str, Any]:
        task = await find_task(slug, key)
        return {
            "detail": await card_detail(task.key),
            "values": {},
            "waiting_values": await service.waiting_on_values(),
            "form_areas": await form_areas(task.project_slug),
            "tab": tab,
        }

    @router.get("/p/{slug}/t/{key}/dialog", response_class=HTMLResponse)
    async def dialog_fragment(request: Request, slug: str, key: str, tab: str = ""):
        return render(request, "_task_dialog.html", **await dialog_context(slug, key, tab))

    @router.get("/p/{slug}/t/{key}/area", response_class=HTMLResponse)
    async def dialog_area_fragment(request: Request, slug: str, key: str):
        return render(request, "_dialog_area.html", t=await find_task(slug, key))

    @router.get("/p/{slug}/t/{key}/view", response_class=HTMLResponse)
    async def view_fragment(request: Request, slug: str, key: str):
        task = await find_task(slug, key)
        detail = await card_detail(task.key)
        return render(request, "_task_view.html", detail=detail)

    @router.get("/p/{slug}/t/{key}/form", response_class=HTMLResponse)
    async def form_fragment(request: Request, slug: str, key: str):
        return await edit_form(request, await find_task(slug, key))

    async def edit_form(
        request: Request,
        task: Task,
        error: str | None = None,
        values: dict[str, str] | None = None,
        saved: bool = False,
        conflict: bool = False,
        warnings: list[str] | None = None,
    ) -> HTMLResponse:
        # Errors come back as 200: htmx does not swap 4xx bodies by default.
        return render(
            request,
            "_task_form.html",
            t=task,
            error=error,
            conflict=conflict,
            saved=saved,
            warnings=warnings or [],
            values=values or {},
            waiting_values=await service.waiting_on_values(),
            form_areas=await form_areas(task.project_slug),
        )

    @router.post("/p/{slug}/t/{key}", response_class=HTMLResponse)
    async def save_task(
        request: Request,
        slug: str,
        key: str,
        version: Annotated[int | None, Form()] = None,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if not same_secret(csrf, csrf_token(token)):
            raise HTTPException(status_code=403, detail="Missing CSRF token")
        task = await find_task(slug, key)
        # A field missing from the form stays as it is; an empty one clears it. Read the raw
        # form: FastAPI turns an empty `Form()` value into None, the same as a missing field.
        form = await request.form()
        values: dict[str, str] = {}
        for name in EDITABLE_FIELDS:
            submitted = form.getlist(name)
            if submitted and isinstance(submitted[-1], str):
                values[name] = submitted[-1]
        changes: dict[str, Any] = {k: (v.strip() or None) for k, v in values.items()}
        if "tracker_logged" in values:
            # The form sends a hidden "0" before the checkbox, so the last value is the state.
            changes["tracker_logged"] = values["tracker_logged"] == "1"
            if changes["tracker_logged"] == task.tracker_logged:
                # Resent unchanged, it is not an explicit mark: new work may still clear it.
                del changes["tracker_logged"]
        if "deploy_done" in values:
            changes["deploy_done"] = values["deploy_done"] == "1"
            if changes["deploy_done"] == task.deploy_done:
                # Resent unchanged: edited deploy notes still clear it.
                del changes["deploy_done"]
        if changes.get("next_step", "") == task.next_step:
            # The form always resends the next step; only an edited one confirms it as current.
            del changes["next_step"]
        try:
            result = await service.update_task_checked(
                task.key, changes, expected_version=version, actor="board"
            )
        except ConflictError:
            fresh = await find_task(slug, key)
            return await edit_form(
                request, fresh, error=SAVE_CONFLICT, values=values, conflict=True
            )
        except DomainError as exc:
            fresh = await find_task(slug, key)
            return await edit_form(request, fresh, error=str(exc), values=values)
        return await edit_form(request, result.task, saved=True, warnings=result.warnings)

    @router.post("/p/{slug}/t/{key}/unbind")
    async def unbind_task_session(
        request: Request,
        slug: str,
        key: str,
        session: Annotated[str | None, Form()] = None,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if not same_secret(csrf, csrf_token(token)):
            raise HTTPException(status_code=403, detail="Missing CSRF token")
        task = await find_task(slug, key)
        htmx = "hx-request" in request.headers
        error = None
        try:
            # `session` is the binding the user saw; a session that took over meanwhile stays.
            await service.unbind_session(task.key, session or None, actor="board")
        except ConflictError:
            fresh = await find_task(slug, key)
            error = (
                f"This task is now bound to {fresh.session_name}; nothing changed."
                if fresh.session_name
                else "No session is bound to this task any more; nothing changed."
            )
        except DomainError as exc:
            if not htmx:
                raise  # plain form post: the app's DomainError handler answers
            error = str(exc)
        if not htmx:
            if error:
                return PlainTextResponse(error, status_code=409)
            return RedirectResponse(f"/t/{task.key}", status_code=303)
        detail = await card_detail(task.key)
        return render(request, "_task_view.html", detail=detail, error=error)

    @router.post("/p/{slug}/t/{key}/bind")
    async def bind_task_session(
        request: Request,
        slug: str,
        key: str,
        session_id: Annotated[int, Form()],
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if not same_secret(csrf, csrf_token(token)):
            raise HTTPException(status_code=403, detail="Missing CSRF token")
        task = await find_task(slug, key)
        htmx = "hx-request" in request.headers
        error = None
        try:
            await service.bind_session_row(task.key, session_id, actor="board")
        except DomainError as exc:
            if not htmx:
                raise  # plain form post: the app's DomainError handler answers
            error = str(exc)
        if not htmx:
            return RedirectResponse(f"/t/{task.key}", status_code=303)
        detail = await card_detail(task.key)
        return render(request, "_task_view.html", detail=detail, error=error)

    async def comment_thread(
        request: Request, task: Task, error: str | None = None, saved: bool = False
    ) -> HTMLResponse:
        _, comments = await service.list_comments(task.key)
        doc_refs = await service.resolve_doc_links(*(c.body_md for c in comments))
        response = render(
            request,
            "_comment_thread.html",
            t=task,
            comments=comments,
            error=error,
            doc_refs=doc_refs,
            wait_reason=await service.comment_wait_reason(task),
        )
        if saved:
            response.headers["X-Relaybay-Comment"] = "saved"  # app.js clears the form
        return response

    @router.get("/p/{slug}/t/{key}/comments", response_class=HTMLResponse)
    async def comments_fragment(request: Request, slug: str, key: str):
        return await comment_thread(request, await find_task(slug, key))

    @router.post("/p/{slug}/t/{key}/comments", response_class=HTMLResponse)
    async def add_comment(
        request: Request,
        slug: str,
        key: str,
        body: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        check_csrf(csrf)
        task = await find_task(slug, key)
        htmx = "hx-request" in request.headers
        try:
            await service.add_owner_comment(task.key, body, actor="owner")
        except DomainError as exc:
            if not htmx:
                raise
            # 200: htmx does not swap 4xx bodies by default.
            return await comment_thread(request, task, error=str(exc))
        if not htmx:
            return RedirectResponse(f"/t/{task.key}", status_code=303)
        return await comment_thread(request, task, saved=True)

    @router.post("/p/{slug}/t/{key}/comments/read", response_class=HTMLResponse)
    async def read_replies(
        request: Request,
        slug: str,
        key: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        check_csrf(csrf)
        task = await find_task(slug, key)
        await service.mark_replies_read(task.key, actor="owner")
        if "hx-request" not in request.headers:
            return RedirectResponse(f"/t/{task.key}", status_code=303)
        return await comment_thread(request, task)

    # --- Review: checklist decisions, pasted screenshots, files ----------------------

    async def review_panel(request: Request, task: Task, error: str | None = None) -> HTMLResponse:
        _, review, _ = await service.review(task.key)
        fresh = await service.get_task(task.key)
        return render(request, "_review.html", t=fresh, review=review, error=error)

    @router.get("/p/{slug}/t/{key}/review", response_class=HTMLResponse)
    async def review_fragment(request: Request, slug: str, key: str):
        return await review_panel(request, await find_task(slug, key))

    @router.post("/p/{slug}/t/{key}/review/{step_id}", response_class=HTMLResponse)
    async def decide_step(
        request: Request,
        slug: str,
        key: str,
        step_id: int,
        decision: Annotated[str, Form()] = "",
        comment: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        board_only(request, csrf)
        task = await find_task(slug, key)
        htmx = "hx-request" in request.headers
        try:
            await service.decide_review_step(task.key, step_id, decision, comment, actor="owner")
        except NotFoundError:
            raise
        except DomainError as exc:
            if not htmx:
                raise
            return await review_panel(request, task, error=str(exc))  # 200: htmx swaps it
        if not htmx:
            return RedirectResponse(f"/p/{slug}?task={task.key}&tab=review", status_code=303)
        return await review_panel(request, task)

    @router.post("/p/{slug}/t/{key}/review/{step_id}/paste")
    async def paste_screenshot(request: Request, slug: str, key: str, step_id: int):
        """A screenshot pasted into a step: the raw image is the body, the CSRF token a header
        (a board page's script sends it)."""
        board_only(request, request.headers.get(CSRF_HEADER, ""))
        task = await find_task(slug, key)
        limit = service.attachment_max_bytes
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                return PlainTextResponse(
                    f"The image is larger than {limit // MB} MB.", status_code=413
                )
        try:
            item, new = await service.attach_pasted(task.key, step_id, bytes(body))
        except NotFoundError:
            raise
        except DomainError as exc:
            return PlainTextResponse(str(exc), status_code=400)
        return PlainTextResponse(
            f"Attached #{item.id}." if new else f"Already attached as #{item.id}.",
            status_code=201 if new else 200,
        )

    @router.post("/p/{slug}/t/{key}/attachments/{attachment_id}/delete")
    async def delete_attachment(
        request: Request,
        slug: str,
        key: str,
        attachment_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        board_only(request, csrf)
        task = await find_task(slug, key)
        await service.remove_attachment(task.key, attachment_id, actor="owner")
        if "hx-request" not in request.headers:
            return RedirectResponse(f"/p/{slug}?task={task.key}&tab=review", status_code=303)
        return await review_panel(request, task)

    # --- Plan: the owner accepts it; the agent writes it over MCP --------------------------

    async def plan_panel(request: Request, task: Task, error: str | None = None) -> HTMLResponse:
        fresh, plan, todo = await service.plan(task.key)
        _, history = await service.plan_history(task.key)
        return render(
            request, "_plan.html", t=fresh, plan=plan, todo=todo, history=history, error=error
        )

    @router.get("/p/{slug}/t/{key}/plan", response_class=HTMLResponse)
    async def plan_fragment(request: Request, slug: str, key: str):
        return await plan_panel(request, await find_task(slug, key))

    @router.post("/p/{slug}/t/{key}/plan/accept", response_class=HTMLResponse)
    async def accept_plan(
        request: Request,
        slug: str,
        key: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        board_only(request, csrf)
        task = await find_task(slug, key)
        htmx = "hx-request" in request.headers
        try:
            await service.accept_plan(task.key, actor="owner")
        except DomainError as exc:
            if not htmx:
                raise
            return await plan_panel(request, task, error=str(exc))  # 200: htmx swaps it
        if not htmx:
            return RedirectResponse(f"/p/{slug}?task={task.key}&tab=plan", status_code=303)
        return await plan_panel(request, task)

    # --- Questions to the owner: answered only here, on the board -------------------------

    async def questions_panel(
        request: Request, task: Task, error: str | None = None
    ) -> HTMLResponse:
        fresh = await service.get_task(task.key)
        return render(
            request,
            "_questions.html",
            t=fresh,
            questions=await service.card_questions(fresh),
            error=error,
        )

    @router.get("/p/{slug}/t/{key}/questions", response_class=HTMLResponse)
    async def questions_fragment(request: Request, slug: str, key: str):
        return await questions_panel(request, await find_task(slug, key))

    @router.post("/questions/{question_id}/answer", response_class=HTMLResponse)
    async def question_answer(
        request: Request,
        question_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
        choice: Annotated[str, Form()] = "",
        text: Annotated[str, Form()] = "",
        place: Annotated[str, Form(alias="from")] = "card",
    ):
        """The owner's answer, from the card or the Inbox: an htmx swap of that panel (with the
        reason on a refusal), or a redirect back for a plain form post."""
        board_only(request, csrf)
        question = await service.get_question(question_id)
        task = await service.get_task(question.task_id) if question.task_id else None
        htmx = "hx-request" in request.headers
        inbox_side = place == "inbox"
        back = "/inbox" if inbox_side or task is None else f"/p/{task.project_slug}?task={task.key}"
        error = None
        try:
            await service.answer_question(
                question_id, choice=choice or None, text=text or None, actor="owner"
            )
        except NotFoundError:
            raise
        except DomainError as exc:
            if not htmx:
                return flash_redirect(request, back, error=str(exc))
            error = str(exc)
        if not htmx or (task is None and not inbox_side):
            if error is not None:
                return flash_redirect(request, back, error=error)
            return flash_redirect(request, back, message=f"Question {question_id} answered.")
        if inbox_side:
            return render(
                request,
                "_inbox.html",
                inbox=await inbox(),
                error=error,
                message=None if error else f"Question {question_id} answered.",
            )
        assert task is not None
        return await questions_panel(request, task, error=error)

    # --- Approvals: decided only here, on the board ---------------------------------------

    async def approvals_panel(
        request: Request, task: Task, error: str | None = None
    ) -> HTMLResponse:
        fresh = await service.get_task(task.key)
        return render(
            request,
            "_approvals.html",
            t=fresh,
            approvals=await service.card_approvals(fresh),
            error=error,
        )

    @router.get("/p/{slug}/t/{key}/approvals", response_class=HTMLResponse)
    async def approvals_fragment(request: Request, slug: str, key: str):
        return await approvals_panel(request, await find_task(slug, key))

    @router.post("/approvals/{approval_id}/decide", response_class=HTMLResponse)
    async def approval_decide(
        request: Request,
        approval_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
        decision: Annotated[str, Form()] = "",
        text: Annotated[str, Form()] = "",
        place: Annotated[str, Form(alias="from")] = "card",
    ):
        """The owner's Approve or Refuse, from the card or the Inbox: an htmx swap of that panel
        (with the reason on a refusal), or a redirect back for a plain form post."""
        board_only(request, csrf)
        approval = await service.get_approval(approval_id)
        task = await service.get_task(approval.task_id)
        htmx = "hx-request" in request.headers
        inbox_side = place == "inbox"
        back = "/inbox" if inbox_side else f"/p/{task.project_slug}?task={task.key}"
        error = None
        done = f"Approval {approval_id} {'approved' if decision == 'approve' else 'refused'}."
        try:
            if decision not in ("approve", "refuse"):
                raise ValidationError("Pick Approve or Refuse.")
            await service.decide_approval(
                approval_id, decision == "approve", text=text or None, actor="owner"
            )
        except NotFoundError:
            raise
        except DomainError as exc:
            if not htmx:
                return flash_redirect(request, back, error=str(exc))
            error = str(exc)
        if not htmx:
            if error is not None:
                return flash_redirect(request, back, error=error)
            return flash_redirect(request, back, message=done)
        if inbox_side:
            return render(
                request,
                "_inbox.html",
                inbox=await inbox(),
                error=error,
                message=None if error else done,
            )
        return await approvals_panel(request, task, error=error)

    @router.get("/files/{attachment_id}")
    async def attachment_file(attachment_id: int) -> Response:
        """A stored screenshot, behind the board cookie, with its checked type; nosniff and the
        CSP come from the security middleware."""
        item, path = await service.attachment_file(attachment_id)
        if not path.is_file():
            raise NotFoundError(f"The file of attachment #{attachment_id} is missing.")
        return FileResponse(
            path,
            media_type=item.mime,
            content_disposition_type="inline",
            filename=item.stored_name,
            headers={"Cache-Control": "private, max-age=86400"},
        )

    # --- Annotations: the viewer's calls. A page's script sends the CSRF token as a header. ---

    def viewer_write(request: Request) -> None:
        board_only(request, request.headers.get(CSRF_HEADER, ""))

    async def limited_body(request: Request, limit: int, refusal: str) -> bytes:
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise HTTPException(status_code=413, detail=refusal)
        return bytes(body)

    async def json_body(request: Request) -> Any:
        raw = await limited_body(request, ANNOTATION_JSON_MAX, "The annotation is too large.")
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):  # RecursionError: nested too deep
            raise ValidationError("The body is not valid JSON.") from None

    def body_field(values: Any) -> Any:
        # A missing key is refused: `{}` must not wipe a pin's comment; null clears it on purpose.
        if not isinstance(values, dict) or "body" not in values:
            raise ValidationError("The body must be an object with body.")
        return values["body"]

    @router.get("/files/{attachment_id}/annotations")
    async def list_annotations(attachment_id: int) -> JSONResponse:
        item, annotations = await service.annotations(attachment_id)
        return JSONResponse(
            {
                "attachment": item.id,
                "annotated": bool(item.annotated_name),
                "annotations": [a.to_dict() for a in annotations],
            }
        )

    @router.post("/files/{attachment_id}/annotations")
    async def add_annotation(request: Request, attachment_id: int) -> JSONResponse:
        viewer_write(request)
        added = await service.add_annotation(attachment_id, await json_body(request))
        return JSONResponse(added.to_dict(), status_code=201)

    @router.post("/files/{attachment_id}/annotations/{annotation_id}")
    async def update_annotation(
        request: Request, attachment_id: int, annotation_id: int
    ) -> JSONResponse:
        viewer_write(request)
        values = await json_body(request)
        updated = await service.update_annotation(attachment_id, annotation_id, body_field(values))
        return JSONResponse(updated.to_dict())

    @router.post("/files/{attachment_id}/annotations/{annotation_id}/delete")
    async def remove_annotation(
        request: Request, attachment_id: int, annotation_id: int
    ) -> JSONResponse:
        viewer_write(request)
        removed = await service.remove_annotation(attachment_id, annotation_id)
        return JSONResponse(removed.to_dict())

    @router.post("/files/{attachment_id}/annotations/{annotation_id}/restore")
    async def restore_annotation(
        request: Request, attachment_id: int, annotation_id: int
    ) -> JSONResponse:
        viewer_write(request)
        restored = await service.restore_annotation(attachment_id, annotation_id)
        return JSONResponse(restored.to_dict())

    @router.post("/files/{attachment_id}/annotations/{annotation_id}/replies")
    async def reply_annotation(
        request: Request, attachment_id: int, annotation_id: int
    ) -> JSONResponse:
        viewer_write(request)
        values = await json_body(request)
        updated = await service.reply_as_owner(attachment_id, annotation_id, body_field(values))
        return JSONResponse(updated.to_dict(), status_code=201)

    @router.post("/files/{attachment_id}/annotated")
    async def upload_annotated(request: Request, attachment_id: int) -> JSONResponse:
        """The flattened PNG: the raw image is the body."""
        viewer_write(request)
        limit = service.attachment_max_bytes
        body = await limited_body(request, limit, f"The image is larger than {limit // MB} MB.")
        item = await service.store_annotated(attachment_id, body)
        return JSONResponse({"attachment": item.id, "size": item.annotated_size}, status_code=201)

    @router.get("/files/{attachment_id}/annotated")
    async def annotated_image(attachment_id: int) -> Response:
        """The latest flattened PNG. Its URL stays when the file is replaced: never cached blind."""
        item, path = await service.annotated_file(attachment_id)
        if not path.is_file():
            raise NotFoundError(f"The annotated image of attachment #{attachment_id} is missing.")
        return FileResponse(
            path,
            media_type="image/png",
            content_disposition_type="inline",
            filename=item.annotated_name,
            headers={"Cache-Control": "private, no-cache"},
        )

    @router.post("/files/{attachment_id}/send-annotations")
    async def send_annotations(request: Request, attachment_id: int) -> JSONResponse:
        viewer_write(request)
        comment = await service.send_annotations(attachment_id)
        return JSONResponse({"comment": comment.id if comment else None})

    # --- Project settings: repositories, archive, areas ------------------------------

    def from_this_machine(request: Request) -> bool:
        """The request comes from a loopback address (not a phone or another computer) and
        names a loopback host: behind a local reverse proxy a remote client also comes from
        127.0.0.1, but the Host it asked for is the published name."""
        client = request.client.host if request.client else ""
        try:
            if not ipaddress.ip_address(client).is_loopback:
                return False
        except ValueError:
            return False
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname or ""
        if host == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def board_only(request: Request, csrf: str) -> None:
        """Board writes come from a signed-in browser (cookie + CSRF), not from a client that
        sends the token as a Bearer header."""
        check_csrf(csrf)
        cookie = request.cookies.get(cookie_name(request, COOKIE_NAME))
        if "authorization" in request.headers or not same_secret(
            cookie, session_cookie_value(token)
        ):
            raise HTTPException(status_code=403, detail=BOARD_ONLY)

    async def project_settings_page(
        request: Request,
        slug: str,
        *,
        error: str | None = None,
        error_target: str = "",
        message: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        project = await service.get_project(slug)
        return await page(
            request,
            "project_settings.html",
            "project_settings",
            project.slug,
            status=status,
            project=project,
            repos=(await service.project_repos(project.slug))[1],
            repo_kinds=REPO_KINDS,
            areas=(await service.project_areas(project.slug))[1],
            area_colors=AREA_COLORS,
            error=error,
            error_target=error_target,
            message=message,
        )

    def confirm_fields(form: Any) -> list[tuple[str, str]]:
        """The submitted fields, to resend with the confirmation."""
        return [
            (k, v)
            for k, v in form.multi_items()
            if isinstance(v, str) and k not in (CSRF_FIELD, "confirm_live")
        ]

    async def settings_write(
        request: Request,
        slug: str,
        csrf: str,
        target: str,
        write: Callable[[Any], Awaitable[Any]],
        anchor: str = "",
        message: str = "Saved.",
    ) -> Response:
        """Run a project settings write; on success back to the page, on failure the page with
        the reason next to the form."""
        board_only(request, csrf)
        form = await request.form()
        try:
            await write(form)
        except NotFoundError:
            raise
        except DomainError as exc:
            return await project_settings_page(
                request, slug, error=str(exc), error_target=target, status=400
            )
        return flash_redirect(request, f"/p/{slug}/settings{anchor}", message=message)

    def confirmed(form: Any) -> bool:
        return form.get("confirm_live") == "1"

    @router.get("/p/{slug}/settings", response_class=HTMLResponse)
    async def project_settings(request: Request, slug: str):
        flash = take_flash(request)
        response = await project_settings_page(request, slug, message=flash.get("message"))
        return shown_once(request, response)

    @router.get("/p/{slug}/environments")
    async def environments_moved(slug: str) -> RedirectResponse:
        """The old Stands & access page (removed in 0.15): its settings moved here."""
        return RedirectResponse(f"/p/{slug}/settings", status_code=301)

    @router.post("/p/{slug}/repos")
    async def add_repo(
        request: Request, slug: str, csrf: Annotated[str, Form(alias=CSRF_FIELD)] = ""
    ):
        async def write(form: Any) -> None:
            await service.save_project_repo(slug, None, **repo_values(form), actor="owner")

        return await settings_write(
            request, slug, csrf, "repo-new", write, "#repos", "Repository added."
        )

    @router.post("/p/{slug}/repos/{repo_id}")
    async def update_repo(
        request: Request,
        slug: str,
        repo_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        async def write(form: Any) -> None:
            await service.save_project_repo(slug, repo_id, **repo_values(form), actor="owner")

        return await settings_write(
            request, slug, csrf, f"repo-{repo_id}", write, "#repos", "Repository saved."
        )

    @router.post("/p/{slug}/repos/{repo_id}/{action}")
    async def change_repo(
        request: Request,
        slug: str,
        repo_id: int,
        action: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if action not in ("up", "down", "delete"):
            raise HTTPException(status_code=404)

        async def write(form: Any) -> None:
            if action == "delete":
                await service.remove_project_repo(slug, repo_id, actor="owner")
            else:
                await service.move_project_repo(
                    slug, repo_id, -1 if action == "up" else 1, actor="owner"
                )

        message = "Repository removed." if action == "delete" else "Order saved."
        return await settings_write(
            request, slug, csrf, f"repo-{repo_id}", write, "#repos", message
        )

    def form_text(form: Any, name: str) -> str | None:
        value = form.get(name)
        return value if isinstance(value, str) else None

    @router.post("/p/{slug}/areas")
    async def add_area(
        request: Request, slug: str, csrf: Annotated[str, Form(alias=CSRF_FIELD)] = ""
    ):
        async def write(form: Any) -> None:
            await service.add_area(
                slug, form_text(form, "name"), color=form_text(form, "color"), actor="owner"
            )

        return await settings_write(request, slug, csrf, "area-new", write, "#areas", "Area added.")

    @router.post("/p/{slug}/areas/{area_id}")
    async def update_area(
        request: Request,
        slug: str,
        area_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        async def write(form: Any) -> None:
            await service.save_area(
                slug,
                area_id,
                name=form_text(form, "name"),
                color=form_text(form, "color"),
                actor="owner",
            )

        return await settings_write(
            request, slug, csrf, f"area-{area_id}", write, "#areas", "Area saved."
        )

    @router.post("/p/{slug}/areas/{area_id}/{action}")
    async def change_area(
        request: Request,
        slug: str,
        area_id: int,
        action: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if action not in ("up", "down", "delete"):
            raise HTTPException(status_code=404)

        async def write(form: Any) -> None:
            if action == "delete":
                await service.delete_area(slug, area_id, actor="owner")
            else:
                await service.move_area(slug, area_id, -1 if action == "up" else 1, actor="owner")

        message = "Area deleted." if action == "delete" else "Order saved."
        return await settings_write(
            request, slug, csrf, f"area-{area_id}", write, "#areas", message
        )

    def repo_values(form: Any) -> dict[str, str | None]:
        return {
            name: (value if isinstance(value := form.get(name), str) else None)
            for name in ("name", "path", "kind")
        }

    # --- Docs & rules: documents, decisions, memory notes, blocks, rules, search --------------

    async def docs_context(slug: str) -> dict[str, Any]:
        """The live part of the page: documents, decisions and notes."""
        project, documents = await service.list_documents(slug)
        _, decisions = await service.list_decisions(
            project.slug, include_superseded=True, limit=DOCS_DECISIONS
        )
        notes = await service.list_notes(project.slug, include_superseded=True)
        return {
            "project": project,
            "pulse": (await service.pulses()).get(project.id),
            "documents": documents,
            "document_groups": mem.group_documents(documents),
            "decisions": [d for d in decisions if d.current],
            "superseded": [d for d in decisions if not d.current],
            "notes": [n for n in notes if n.current],
            "old_notes": [n for n in notes if not n.current],
        }

    async def docs_page(
        request: Request,
        slug: str,
        *,
        q: str = "",
        error: str | None = None,
        error_target: str = "",
        draft: dict[str, str] | None = None,
        message: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        context = await docs_context(slug)
        project = context["project"]
        q = q.strip()[:SEARCH_MAX]
        hits, search_error = [], None
        if q:
            try:
                hits = await service.search(q, project=project.slug, limit=30)
            except ValidationError as exc:
                search_error = str(exc)
        return await page(
            request,
            "docs.html",
            "docs",
            project.slug,
            status=status,
            **context,
            doc_kinds=mem.DOC_KINDS,
            blocks=await service.list_blocks(project.slug),
            global_blocks=await service.list_blocks(None),
            rules=fmt.rules_text(await service.rules(project.slug)),
            q=q,
            hits=hits,
            search_error=search_error,
            error=error,
            error_target=error_target,
            draft=draft or {},
            message=message,
            last_event_id=last_event_id,
        )

    @router.get("/p/{slug}/docs", response_class=HTMLResponse)
    async def docs(request: Request, slug: str, q: str = ""):
        flash = take_flash(request)
        response = await docs_page(request, slug, q=q, message=flash.get("message"))
        return shown_once(request, response)

    @router.get("/p/{slug}/docs-live", response_class=HTMLResponse)
    async def docs_live(request: Request, slug: str):
        return render(request, "_docs_live.html", **await docs_context(slug))

    @router.post("/p/{slug}/docs/blocks")
    async def save_block(
        request: Request, slug: str, csrf: Annotated[str, Form(alias=CSRF_FIELD)] = ""
    ):
        board_only(request, csrf)
        form = await request.form()
        label = str(form.get("label") or "").strip().lower()
        scope = str(form.get("scope") or "project")
        body = str(form.get("body") or "")
        limit_text = str(form.get("char_limit") or "").strip()
        version_text = str(form.get("base_version") or "0").strip()
        target = "block-new" if version_text == "0" else f"block-{scope}-{label}"
        try:
            saved = await service.set_block(
                label,
                body,
                int(version_text) if version_text.isdigit() else -1,
                project=slug if scope == "project" else None,
                description=str(form.get("description") or ""),
                char_limit=int(limit_text) if limit_text.isdigit() else None,
                owner_only=form.get("owner_only") == "1",
                by_owner=True,
            )
        except NotFoundError:
            raise
        except DomainError as exc:
            return await docs_page(
                request,
                slug,
                error=str(exc),
                error_target=target,
                draft={target: body},
                status=400,
            )
        anchor = f"#block-{saved.scope}-{saved.label}"
        return flash_redirect(
            request, f"/p/{slug}/docs{anchor}", message=f"Block {saved.label} saved."
        )

    @router.post("/p/{slug}/docs/new")
    async def new_document(
        request: Request, slug: str, csrf: Annotated[str, Form(alias=CSRF_FIELD)] = ""
    ):
        board_only(request, csrf)
        form = await request.form()
        fields = {name: str(form.get(name) or "") for name in DOC_NEW_FIELDS}
        on_disk = bool(fields["source_path"].strip())  # "A file on disk": relaybay reads it
        target = "doc-file" if on_disk else "doc-new"
        try:
            saved = await service.update_document(
                slug,
                fields["doc"].strip().lower(),
                "-" if on_disk else fields["body"],
                fields["reason"],
                0,
                title=fields["title"] or None,
                kind=fields["kind"].strip().lower() or None,
                source_url=fields["source_url"] or None,
                source_path=fields["source_path"] if on_disk else None,
                author="owner",
            )
        except DomainError as exc:
            await service.get_project(slug)  # an unknown project stays a 404
            return await docs_page(
                request,
                slug,
                error=str(exc),
                error_target=target,
                draft={f"{target}-{name}": value for name, value in fields.items()},
                status=400,
            )
        warning = await service.change_doc_warning(saved)
        return flash_redirect(
            request,
            f"/p/{slug}/docs/{saved.slug}",
            message=" ".join([f"Document {saved.slug} created.", *([warning] if warning else [])]),
        )

    @router.get("/p/{slug}/docs/{doc}", response_class=HTMLResponse)
    async def document_page(
        request: Request, slug: str, doc: str, version: int | None = None, q: str = ""
    ):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        found, text = await service.get_document(slug, doc, version=version)
        versions, changes = [], []
        if found.is_file:
            _, changes = await service.file_history(slug, doc)
        else:
            _, versions = await service.document_history(slug, doc)
        editable = (
            found.shown_version == found.version and not found.source_url and not found.is_file
        )
        edit_url = f"/p/{found.project_slug}/docs/{found.slug}/edit" if editable else None
        changing = {}
        if version is None:
            _, rows, _ = await service.document_outline(slug, doc)
            changing = await service.change_marks(found, rows)
        else:
            rows = doc_toc_rows(text)
        q = q.strip()[:SEARCH_MAX]
        hits, search_error = [], None
        if q:
            try:
                _, hits = await service.search_documents(slug, q, doc=found.slug, limit=30)
            except ValidationError as exc:
                search_error = str(exc)
        flash = take_flash(request)
        response = await page(
            request,
            "document.html",
            "docs",
            found.project_slug,
            project=await service.get_project(slug),
            doc=found,
            body_html=render_document(text, edit_url, changing, found.project_slug),
            toc=doc_toc(rows),
            versions=versions,
            changes=changes,
            edit_url=edit_url,
            q=q,
            hits=hits,
            search_error=search_error,
            message=flash.get("message"),
            error=flash.get("error"),
            last_event_id=last_event_id,
        )
        return shown_once(request, response)

    @router.post("/p/{slug}/docs/{doc}/delete")
    async def delete_document(
        request: Request,
        slug: str,
        doc: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
        confirm: Annotated[str, Form()] = "",
        base_version: Annotated[str, Form()] = "",
        reason: Annotated[str, Form()] = "",
    ) -> Response:
        """The document page's "Delete document", with the document's name typed again."""
        board_only(request, csrf)
        back = f"/p/{slug}/docs/{doc}#delete"
        try:
            found = await service.document_meta(slug, doc)
        except NotFoundError:
            await service.get_project(slug)  # an unknown project stays a 404
            # A second submit after the deletion (back button, double click).
            return flash_redirect(
                request, f"/p/{slug}/docs", message=f"There is no document {doc} (any more)."
            )
        if confirm.strip().lower() != found.slug:
            return flash_redirect(
                request,
                back,
                error=f"Deleting {found.slug} cannot be undone: confirm with its name,"
                f" {found.slug}. Nothing was deleted.",
            )
        base = base_version.strip()
        try:
            gone, path = await service.delete_document(
                slug,
                found.slug,
                reason.strip() or "deleted on the board",
                int(base) if base.isdigit() else -1,
                by_owner=True,
            )
        except DomainError as exc:  # changed meanwhile, or the export could not be written
            return flash_redirect(request, back, error=str(exc))
        return flash_redirect(
            request,
            f"/p/{gone.project_slug}/docs",
            message=f"Deleted the document {gone.slug}; its export is deleted/{path.name} in the"
            " data folder.",
        )

    async def document_edit_page(
        request: Request,
        found: mem.Document,
        section: str | None,
        text: str,
        base_version: int,
        *,
        reason: str = "",
        error: str | None = None,
        note: str | None = None,
        current: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        """The edit form. `found`, `base_version` and `current` come from one read, so the text
        shown to merge and the version the next save starts from always belong together."""
        return await page(
            request,
            "document_edit.html",
            "docs",
            found.project_slug,
            status=status,
            project=await service.get_project(found.project_slug),
            doc=found,
            section=section,
            text=text,
            base_version=base_version,
            reason=reason,
            error=error,
            note=note,
            current=current,
        )

    @router.get("/p/{slug}/docs/{doc}/edit", response_class=HTMLResponse)
    async def document_edit(request: Request, slug: str, doc: str, section: str = ""):
        wanted = section.strip().lstrip("#").casefold() or None
        found, text = await service.get_document(slug, doc, section=wanted)
        if found.is_file:
            return flash_redirect(
                request,
                f"/p/{found.project_slug}/docs/{found.slug}",
                message="This document lives in a file; edit the file itself.",
            )
        if found.source_url:
            return flash_redirect(
                request,
                f"/p/{found.project_slug}/docs/{found.slug}",
                message="This document lives in the repository; change it there.",
            )
        return await document_edit_page(request, found, wanted, text, found.version)

    @router.post("/p/{slug}/docs/{doc}/edit", response_class=HTMLResponse)
    async def save_document(
        request: Request, slug: str, doc: str, csrf: Annotated[str, Form(alias=CSRF_FIELD)] = ""
    ):
        board_only(request, csrf)
        found = await service.document_meta(slug, doc)
        if found.is_file:  # the page stays read-only for a file document (design 0027, F3)
            return flash_redirect(
                request,
                f"/p/{found.project_slug}/docs/{found.slug}",
                message="This document lives in a file; edit the file itself.",
            )
        form = await request.form()
        body = str(form.get("body") or "")
        reason = str(form.get("reason") or "")
        section = str(form.get("section") or "").strip().lstrip("#").casefold() or None
        base_text = str(form.get("base_version") or "").strip()
        base = int(base_text) if base_text.isdigit() else -1
        try:
            saved = await service.update_document(
                slug, doc, body, reason, base, section=section, author="owner"
            )
        except NotFoundError:
            raise
        except ConflictError:
            found, current = await service.get_document(slug, doc)
            note = None
            if section and any(s.anchor == section for s in mem.sections(current)):
                current = mem.section_text(current, section)
            elif section:
                note = (
                    f"Section #{section} is no longer in the document: this is now an edit of"
                    " the whole document. Your text is the section you typed; merge it into the"
                    " current text."
                )
                section = None
            part = "section" if section else "text"
            return await document_edit_page(
                request,
                found,
                section,
                body,
                found.version,
                reason=reason,
                error=f"{found.slug} is at version {found.version}, not {base}: someone changed"
                f" it while you were editing. Merge the current {part} below into yours and"
                " save again.",
                note=note,
                current=current,
                status=409,
            )
        except DomainError as exc:
            found, _ = await service.get_document(slug, doc)
            return await document_edit_page(
                request, found, section, body, base, reason=reason, error=str(exc), status=400
            )
        anchor = f"#{section}" if section else ""
        warning = await service.change_doc_warning(saved)
        return flash_redirect(
            request,
            f"/p/{slug}/docs/{saved.slug}{anchor}",
            message=" ".join(
                [f"Saved as version {saved.version}.", *([warning] if warning else [])]
            ),
        )

    @router.get("/p/{slug}/docs/{doc}/diff", response_class=HTMLResponse)
    async def document_diff(
        request: Request,
        slug: str,
        doc: str,
        from_version: Annotated[int, Query(alias="from")],
        to_version: Annotated[int, Query(alias="to")],
    ):
        last_event_id = await service.last_event_id()
        found, lines = await service.document_diff(slug, doc, from_version, to_version)
        _, versions = await service.document_history(slug, doc)
        return await page(
            request,
            "document_diff.html",
            "docs",
            found.project_slug,
            project=await service.get_project(slug),
            doc=found,
            lines=lines,
            versions=versions,
            from_version=from_version,
            to_version=to_version,
            last_event_id=last_event_id,
        )

    @router.get("/events")
    async def events(
        project: str | None = None,
        last_event_id_query: Annotated[int | None, Query(alias="last_event_id")] = None,
        last_event_id_header: Annotated[str | None, Header(alias="last-event-id")] = None,
    ):
        project_id = (await service.get_project(project)).id if project else None
        last_id = last_event_id_query
        # The header comes from the browser's own reconnect and is newer than the URL.
        if last_event_id_header and last_event_id_header.strip().isdigit():
            last_id = int(last_event_id_header)
        stream = event_stream(
            service,
            project_id=project_id,
            last_event_id=last_id,
            replay_limit=settings.replay_limit,
            heartbeat=settings.heartbeat_seconds,
        )
        return StreamingResponse(
            stream,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def integrations_plan(mode: str, detection: machine_setup.Detection, remove: bool = False):
        return machine_setup.make_plan(
            base_url=settings.base_url,
            token=token,
            token_path=settings.token_path,
            paths=machine_setup.claude_paths(settings.claude_home),
            detection=detection,
            mode=mode,
            remove=remove,
        )

    async def integrations_page(
        request: Request,
        mode: str,
        *,
        message: str | None = None,
        error: str | None = None,
        checks: list[machine_setup.Check] | None = None,
    ) -> HTMLResponse:
        if mode not in machine_setup.MODES:
            mode = machine_setup.DEFAULT_MODE
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        # `claude --version` may take a moment: keep the event loop free meanwhile.
        detection = await asyncio.to_thread(machine_setup.detect)
        context = {
            "plan": integrations_plan(mode, detection),
            "remove_plan": integrations_plan(mode, detection, remove=True),
            "mode": mode,
            "modes": machine_setup.MODES,
            "message": message,
            "error": error,
            "checks": checks,
            "unlinked": await service.unlinked_hook_sessions(),
        }
        if "hx-request" in request.headers:
            return render(request, "_integrations.html", **context)
        return await page(
            request,
            "integrations.html",
            "settings",
            **context,
            last_event_id=last_event_id,
        )

    def check_csrf(value: str) -> None:
        if not same_secret(value, csrf_token(token)):
            raise HTTPException(status_code=403, detail="Missing CSRF token")

    @router.get("/settings")
    async def settings_index() -> Response:
        return RedirectResponse("/settings/integrations", status_code=303)

    @router.get("/settings/notifications", response_class=HTMLResponse)
    async def notifications(request: Request):
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        return await page(request, "notifications.html", "settings", last_event_id=last_event_id)

    @router.get("/settings/integrations", response_class=HTMLResponse)
    async def integrations(request: Request, mode: str = machine_setup.DEFAULT_MODE):
        flash = take_flash(request)
        checks = [
            machine_setup.Check(bool(c[0]), str(c[1]), str(c[2]))
            for c in flash.get("checks") or []
            if isinstance(c, list) and len(c) == 3
        ]
        response = await integrations_page(
            request,
            mode,
            message=flash.get("message"),
            error=flash.get("error"),
            checks=checks or None,
        )
        return shown_once(request, response)

    @router.post("/settings/integrations/{action}", response_class=HTMLResponse)
    async def integrations_action(
        request: Request,
        action: str,
        mode: Annotated[str, Form()] = machine_setup.DEFAULT_MODE,
        expect: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        check_csrf(csrf)
        if mode not in machine_setup.MODES:
            mode = machine_setup.DEFAULT_MODE

        async def answer(
            message: str | None = None,
            error: str | None = None,
            checks: list[machine_setup.Check] | None = None,
        ) -> Response:
            # htmx swaps the fragment in place; a plain form post goes POST → 303 → GET.
            if "hx-request" in request.headers:
                return await integrations_page(
                    request, mode, message=message, error=error, checks=checks
                )
            rows = [[c.ok, c.name, c.detail[:200]] for c in checks or []]
            url = f"/settings/integrations?{urlencode({'mode': mode})}"
            return flash_redirect(request, url, message=message, error=error, checks=rows)

        if action == "check":
            checks = await asyncio.to_thread(
                machine_setup.run_check,
                base_url=settings.base_url,
                token=token,
                paths=machine_setup.claude_paths(settings.claude_home),
            )
            return await answer(checks=checks)
        if action not in ("apply", "remove"):
            raise HTTPException(status_code=404)
        detection = await asyncio.to_thread(machine_setup.detect)
        plan = integrations_plan(mode, detection, remove=action == "remove")
        if plan.error or plan.hooks is None:
            return await answer(error=plan.error)
        try:
            # `expect` is the hash of the plan shown on the page: write only what was approved.
            backup = machine_setup.write_change(plan.hooks, expect=expect)
        except (machine_setup.SetupError, OSError) as exc:
            return await answer(error=str(exc))
        if not plan.hooks.changed:
            message = "Nothing to change."
        else:
            done = "Removed relaybay's hooks from" if action == "remove" else "Wrote"
            message = f"{done} {plan.hooks.path}" + (f" (backup: {backup.name})" if backup else "")
        return await answer(message=message)

    # --- Settings → Policy -------------------------------------------------------------

    async def policy_scopes() -> list[str]:
        scopes = ["global"]
        for item in await service.list_projects():
            scopes.append(item.project.slug)
            _, items = await service.environments(item.project.slug)
            scopes.extend(f"{item.project.slug}/{e.name}" for e in items)
        return scopes

    async def policy_page(
        request: Request,
        scope: str = "global",
        *,
        text: str | None = None,
        error: str | None = None,
        preview: Any = None,
        widened: list[str] | None = None,
        confirm: dict[str, Any] | None = None,
        message: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        scopes = await policy_scopes()
        if scope not in scopes:
            scope = "global"
        project, _, environment = scope.partition("/")
        effective = (
            service.global_policy()
            if scope == "global"
            else await service.effective_policy(project, environment or None)
        )
        return await page(
            request,
            "policy.html",
            "settings",
            status=status,
            scope=scope,
            scopes=scopes,
            effective=effective,
            global_policy=service.global_policy(),
            policy_file=service.policy_file,
            layers=await service.policy_layers(),
            layer_text=await service.policy_layer_text(scope) if text is None else text,
            presets=PRESETS,
            proposals=await service.policy_proposals(),
            error=error,
            preview=preview,
            widened=widened,
            confirm=confirm,
            message=message,
            last_event_id=last_event_id,
        )

    async def policy_write(
        request: Request, csrf: str, scope: str, write: Callable[[Any], Awaitable[str]]
    ) -> Response:
        """A Settings → Policy write: back to the page, or the page with the reason, or a
        confirmation when the change widens agents' access on live."""
        board_only(request, csrf)
        form = await request.form()
        try:
            message = await write(form)
        except ConfirmationNeeded as exc:
            confirm = {
                "action": str(request.url.path),
                "message": str(exc),
                "fields": confirm_fields(form),
            }
            return await policy_page(request, scope, text=form.get("body"), confirm=confirm)
        except NotFoundError:
            raise
        except DomainError as exc:
            return await policy_page(
                request, scope, text=form.get("body"), error=str(exc), status=400
            )
        url = "/settings/policy" + (f"?{urlencode({'scope': scope})}" if scope != "global" else "")
        return flash_redirect(request, url, message=message)

    @router.get("/settings/policy", response_class=HTMLResponse)
    async def policy_settings(request: Request, scope: str = "global"):
        flash = take_flash(request)
        response = await policy_page(request, scope, message=flash.get("message"))
        return shown_once(request, response)

    @router.get("/settings/policy/proposals", response_class=HTMLResponse)
    async def policy_proposals_fragment(request: Request):
        return render(request, "_policy_proposals.html", proposals=await service.policy_proposals())

    @router.post("/settings/policy/layer", response_class=HTMLResponse)
    async def policy_layer(
        request: Request,
        scope: Annotated[str, Form()] = "global",
        body: Annotated[str, Form()] = "",
        action: Annotated[str, Form()] = "save",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if action == "preview":
            board_only(request, csrf)
            try:
                after, widened = await service.preview_policy(scope, body)
            except NotFoundError:
                raise
            except DomainError as exc:
                return await policy_page(request, scope, text=body, error=str(exc), status=400)
            return await policy_page(request, scope, text=body, preview=after, widened=widened)

        async def write(form: Any) -> str:
            saved = await service.save_policy_layer(
                scope, body, confirm_live=confirmed(form), actor="owner"
            )
            return f"Saved the {saved} policy."

        return await policy_write(request, csrf, scope, write)

    @router.post("/settings/policy/preset", response_class=HTMLResponse)
    async def policy_preset(
        request: Request,
        preset: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        async def write(form: Any) -> str:
            await service.set_preset(preset, confirm_live=confirmed(form), actor="owner")
            return f"Preset set to {preset}."

        return await policy_write(request, csrf, "global", write)

    @router.post("/settings/policy/proposals/{proposal_id}/{decision}", response_class=HTMLResponse)
    async def decide_policy_proposal(
        request: Request,
        proposal_id: int,
        decision: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if decision not in ("accept", "reject"):
            raise HTTPException(status_code=404)

        async def write(form: Any) -> str:
            decided = await service.decide_policy_proposal(
                proposal_id, decision == "accept", confirm_live=confirmed(form), actor="owner"
            )
            return f"Policy proposal #{decided.id} {decided.status}."

        return await policy_write(request, csrf, "global", write)

    # --- Settings → Rules --------------------------------------------------------------

    async def rules_page(
        request: Request,
        scope: str = "global",
        *,
        error: str | None = None,
        confirm: dict[str, Any] | None = None,
        message: str | None = None,
        status: int = 200,
    ) -> HTMLResponse:
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        scopes = await service.rule_scopes()
        if scope not in scopes:
            scope = "global"
        rules = await service.rules_of_scope(scope)
        return await page(
            request,
            "rules.html",
            "settings",
            status=status,
            scope=scope,
            scopes=scopes,
            rules=rules,
            rules_md=rules_markdown(rules),
            versions=await service.rule_versions(scope),
            proposals=await service.rule_proposals(),
            diffs=await service.rule_proposal_diffs(),
            version_error=await service.rule_version_error(scope),
            decided=await service.decided_rule_proposals(scope),
            coordinators=service.coordinators,
            config_differs=scope == "global" and rules.body != service.config_rules.body,
            error=error,
            confirm=confirm,
            message=message,
            last_event_id=last_event_id,
        )

    async def rules_write(
        request: Request, csrf: str, scope: str, write: Callable[[Any], Awaitable[str]]
    ) -> Response:
        """A Settings → Rules write: back to the page, or the page with the reason, or the
        confirmation a rollback asks for."""
        board_only(request, csrf)
        form = await request.form()
        try:
            message = await write(form)
        except ConfirmationNeeded as exc:
            confirm = {
                "action": str(request.url.path),
                "message": str(exc),
                "fields": confirm_fields(form),
            }
            return await rules_page(request, scope, confirm=confirm)
        except NotFoundError:
            raise
        except DomainError as exc:
            return await rules_page(request, scope, error=str(exc), status=400)
        url = "/settings/rules" + (f"?{urlencode({'scope': scope})}" if scope != "global" else "")
        return flash_redirect(request, url, message=message)

    @router.get("/settings/rules", response_class=HTMLResponse)
    async def rules_settings(request: Request, scope: str = "global"):
        flash = take_flash(request)
        response = await rules_page(request, scope, message=flash.get("message"))
        return shown_once(request, response)

    @router.get("/settings/rules/proposals", response_class=HTMLResponse)
    async def rule_proposals_fragment(request: Request):
        return render(
            request,
            "_rule_proposals.html",
            proposals=await service.rule_proposals(),
            diffs=await service.rule_proposal_diffs(),
        )

    @router.post("/settings/rules/notices/{version_id}/read")
    async def close_rule_notice(
        request: Request,
        version_id: int,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        board_only(request, csrf)
        await service.close_rule_notice(version_id, actor="owner")
        return RedirectResponse("/inbox", status_code=303)

    @router.post("/settings/rules/rollback", response_class=HTMLResponse)
    async def rules_rollback(
        request: Request,
        scope: Annotated[str, Form()] = "global",
        number: Annotated[int, Form()] = 0,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        async def write(form: Any) -> str:
            canonical, made = await service.rollback_rules(
                scope, number, confirmed=confirmed(form), actor="owner"
            )
            return f"The {canonical} rules are now v{made}, equal to v{number}."

        return await rules_write(request, csrf, scope, write)

    @router.post("/settings/rules/proposals/{proposal_id}/{decision}", response_class=HTMLResponse)
    async def decide_rule_proposal(
        request: Request,
        proposal_id: int,
        decision: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ):
        if decision not in ("accept", "reject"):
            raise HTTPException(status_code=404)
        board_only(request, csrf)
        proposal = await service.rule_proposal(proposal_id)

        async def write(form: Any) -> str:
            decided = await service.decide_rule_proposal(
                proposal_id, decision == "accept", actor="owner"
            )
            made = f" as v{decided.version}" if decided.version else ""
            return f"Rules proposal #{decided.id} {decided.status}{made}."

        return await rules_write(request, csrf, proposal.scope, write)

    # --- Board writes that answer with a flash; the done card's archive ----------------------

    def back_to(value: str, default: str) -> str:
        """Only a local path (`safe_next`): a form field must not send the browser elsewhere."""
        safe = safe_next(value)
        return safe if value and safe == value else default

    async def board_write(
        request: Request, csrf: str, write: Callable[[], Awaitable[str]], back: str = "/inbox"
    ) -> Response:
        board_only(request, csrf)
        try:
            message = await write()
        except NotFoundError:
            raise
        except DomainError as exc:
            return flash_redirect(request, back, error=str(exc))
        return flash_redirect(request, back, message=message)

    @router.post("/inbox/worktrees/seen")
    async def leftover_worktrees_seen(
        request: Request, csrf: Annotated[str, Form(alias=CSRF_FIELD)] = ""
    ) -> Response:
        async def write() -> str:
            await service.dismiss_leftover_worktrees(actor="owner")
            return "The list of leftover worktrees is gone; the folders stay."

        return await board_write(request, csrf, write)

    async def archive_answer(
        request: Request, slug: str, key: str, archived: bool, target: str, csrf: str
    ) -> Response:
        """The done card's Archive / Back from the archive: from the card menu (board.js, JSON)
        or the task view (htmx, `target=view`). A refusal is the plain-text error of every board
        write."""
        board_only(request, csrf)
        task = await find_task(slug, key)
        error = None
        try:
            task = await service.set_archived(task.key, archived, actor="owner")
        except DomainError as exc:
            if target != "view" or "hx-request" not in request.headers:
                raise
            error = str(exc)  # htmx swaps only a 200: the view shows why
        if target == "view" and "hx-request" not in request.headers:
            return RedirectResponse(f"/t/{task.key}", status_code=303)
        if target == "view":
            detail = await card_detail(task.key)
            return render(request, "_task_view.html", detail=detail, error=error)
        return JSONResponse({"archived": task.archived_at is not None})

    @router.post("/p/{slug}/t/{key}/archive")
    async def archive_task(
        request: Request,
        slug: str,
        key: str,
        target: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        return await archive_answer(request, slug, key, True, target, csrf)

    @router.post("/p/{slug}/t/{key}/unarchive")
    async def unarchive_task(
        request: Request,
        slug: str,
        key: str,
        target: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        return await archive_answer(request, slug, key, False, target, csrf)

    @router.post("/p/{slug}/archive")
    async def archive_shown(
        request: Request,
        slug: str,
        keys: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        """A column's "Archive all shown" (board.js): the keys of the cards on screen."""
        board_only(request, csrf)
        batch, done = await service.archive_shown(slug, keys.split(), actor="owner")
        count = f"{len(done)} card{'' if len(done) == 1 else 's'}"
        message = f"Archived {count}." if done else "Nothing to archive: the cards had moved."
        return JSONResponse({"batch": batch, "keys": done, "message": message})

    @router.post("/p/{slug}/archive/undo")
    async def archive_undo(
        request: Request,
        slug: str,
        batch: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        board_only(request, csrf)
        back = await service.undo_archive(slug, batch, actor="owner")
        count = f"{len(back)} card{'' if len(back) == 1 else 's'}"
        message = f"Brought back {count}." if back else "Nothing to bring back."
        return JSONResponse({"keys": back, "message": message})

    # Before /p/{slug}/project/{action}, which knows only archive and unarchive.
    @router.post("/p/{slug}/project/delete")
    async def delete_project(
        request: Request,
        slug: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
        confirm: Annotated[str, Form()] = "",
    ) -> Response:
        """Project settings: "Delete project", only for an archived project, with its slug typed."""
        board_only(request, csrf)
        try:
            path = await service.delete_project(slug, confirm, actor="owner")
        except NotFoundError:
            # A second submit after the deletion (back button, double click).
            return flash_redirect(
                request, "/?archived=1", message=f"There is no project {slug} (any more)."
            )
        except DomainError as exc:  # a refusal, or the export could not be written
            return await project_settings_page(
                request, slug, error=str(exc), error_target="delete", status=400
            )
        return flash_redirect(
            request,
            "/?archived=1",
            message=f"Deleted the project {slug}; its export is deleted/{path.name} in the data"
            " folder.",
        )

    @router.post("/p/{slug}/project/{action}")
    async def archive_project(
        request: Request,
        slug: str,
        action: str,
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        """Project settings: "Archive project" / "Back from the archive"."""
        if action not in ("archive", "unarchive"):
            raise HTTPException(status_code=404)
        board_only(request, csrf)
        project = await service.set_project_archived(slug, action == "archive", actor="owner")
        if action == "archive":
            return flash_redirect(
                request,
                "/?archived=1",
                message=f"{project.name} is in the archive; Back from the archive on its"
                " Settings page brings it back.",
            )
        return flash_redirect(
            request, f"/p/{project.slug}/settings#archive", message="Back from the archive."
        )

    # --- Backlog -------------------------------------------------------------------------

    async def backlog_context(
        project: str | None,
        status: str,
        area: str,
        assignee: str,
        show_history: bool,
        kind: str = "",
        q: str = "",
    ) -> dict[str, Any]:
        status = status if status in BACKLOG_STATUSES else ""
        area = area.strip()[:SEARCH_MAX]
        assignee = assignee.strip()[:ASSIGNEE_MAX]
        kind = kind if kind in (*KINDS, NO_KIND) else ""
        q = q.strip()[:QUERY_MAX]
        search_error = None
        try:
            items = await service.list_backlog(
                project=project,
                status=status or None,
                area=[area] if area else None,  # one free text, never split
                assignee=assignee or None,
                kind=kind or None,
                query=q or None,
                limit=BACKLOG_ROWS,
            )
        except ValidationError as exc:  # a search box without a single word
            items, search_error = [], str(exc)
        open_items = [b for b in items if b.status in ("new", "later")]
        history = [b for b in items if b.status in ("planned", "done", "declined")]
        query = {"status": status, "area": area, "assignee": assignee, "kind": kind, "q": q}
        live_query = {**query, "project": project or "", "history": "1" if show_history else ""}
        return {
            "fragment_qs": urlencode({k: v for k, v in live_query.items() if v}),
            "backlog_project": await service.get_project(project) if project else None,
            "open_items": open_items,
            "history": history,
            "show_history": show_history or status in ("planned", "done", "declined"),
            "status_filter": status,
            "area_filter": area,
            "assignee_filter": assignee,
            "areas": await service.backlog_areas(project),
            "assignees": await service.backlog_assignees(project),
            "statuses": BACKLOG_STATUSES,
            "kinds": KINDS,
            "kind_filter": kind,
            "query_filter": q,
            "search_error": search_error,
            "filter_qs": urlencode({k: v for k, v in query.items() if v}),
        }

    async def backlog_page(
        request: Request,
        project: str | None,
        status: str,
        area: str,
        assignee: str,
        history: bool,
        kind: str,
        q: str,
    ) -> Response:
        last_event_id = await service.last_event_id()  # before the data, see projects_page
        flash = take_flash(request)
        context = await backlog_context(project, status, area, assignee, history, kind, q)
        response = await page(
            request,
            "backlog.html",
            "backlog",
            project,
            **context,
            projects=await project_rows(),
            message=flash.get("message"),
            error=flash.get("error"),
            last_event_id=last_event_id,
        )
        return shown_once(request, response)

    @router.get("/backlog", response_class=HTMLResponse)
    async def all_backlog(
        request: Request,
        status: str = "",
        area: str = "",
        assignee: str = "",
        history: bool = False,
        kind: str = "",
        q: str = "",
    ):
        return await backlog_page(request, None, status, area, assignee, history, kind, q)

    @router.get("/p/{slug}/backlog", response_class=HTMLResponse)
    async def project_backlog(
        request: Request,
        slug: str,
        status: str = "",
        area: str = "",
        assignee: str = "",
        history: bool = False,
        kind: str = "",
        q: str = "",
    ):
        project = await service.get_project(slug)
        return await backlog_page(request, project.slug, status, area, assignee, history, kind, q)

    @router.get("/fragments/backlog", response_class=HTMLResponse)
    async def backlog_fragment(
        request: Request,
        project: str = "",
        status: str = "",
        area: str = "",
        assignee: str = "",
        history: bool = False,
        kind: str = "",
        q: str = "",
    ):
        context = await backlog_context(project or None, status, area, assignee, history, kind, q)
        return render(request, "_backlog.html", **context)

    def backlog_url(project: str, back: str) -> str:
        default = f"/p/{project}/backlog" if project else "/backlog"
        return back_to(back, default)

    @router.post("/backlog/new")
    async def backlog_new(
        request: Request,
        project: Annotated[str, Form()] = "",
        title: Annotated[str, Form()] = "",
        body: Annotated[str, Form()] = "",
        area: Annotated[str, Form()] = "",
        back: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        async def write() -> str:
            item = await service.add_backlog_item(
                project, title, body=body, area=area, by_owner=True
            )
            return f"Backlog item #{item.id} added."

        return await board_write(request, csrf, write, backlog_url(project, back))

    # Before the decision route, which would take `queue` as a decision.
    @router.post("/backlog/{item_id}/queue")
    async def backlog_queue(
        request: Request,
        item_id: int,
        priority: Annotated[str, Form()] = "",
        assignee: Annotated[str, Form()] = "",
        back: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        async def write() -> str:
            item = await service.set_backlog_queue(item_id, priority, assignee, actor="owner")
            return f"Backlog item #{item.id} saved."

        return await board_write(request, csrf, write, back_to(back, "/backlog"))

    @router.post("/backlog/seen")
    async def backlog_seen(request: Request) -> Response:
        """The items that scrolled into view (app.js, JSON `{"ids": [...]}`, CSRF in the
        header): their "new" mark goes on the next render."""
        board_only(request, request.headers.get(CSRF_HEADER, ""))
        try:
            data = await request.json()
            ids = [int(i) for i in data.get("ids", [])]
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(status_code=400, detail="ids must be a list of numbers") from exc
        return JSONResponse({"seen": await service.mark_backlog_seen(ids)})

    @router.post("/backlog/{item_id}/{decision}")
    async def backlog_decide(
        request: Request,
        item_id: int,
        decision: str,
        reason: Annotated[str, Form()] = "",
        link: Annotated[str, Form()] = "",
        back: Annotated[str, Form()] = "",
        csrf: Annotated[str, Form(alias=CSRF_FIELD)] = "",
    ) -> Response:
        if decision not in ("plan", "later", "done", "decline", "new"):
            raise HTTPException(status_code=404)

        async def write() -> str:
            item = await service.decide_backlog(
                item_id, decision, reason, link=link or None, actor="owner"
            )
            if item.task_key:
                return f"Backlog item #{item.id} planned as {item.task_key}."
            return f"Backlog item #{item.id}: {item.status}."

        return await board_write(request, csrf, write, back_to(back, "/backlog"))

    @router.get("/favicon.ico")
    async def favicon() -> Response:
        # Browsers take a PNG under this name; drawn by packaging/icons/make_icons.py.
        return FileResponse(STATIC_DIR / "favicon.png", media_type="image/png")

    return router
