# relaybay

[![CI](https://github.com/Codenator81/relaybay/actions/workflows/ci.yml/badge.svg)](https://github.com/Codenator81/relaybay/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/relaybay)](https://pypi.org/project/relaybay/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Docs](https://github.com/Codenator81/relaybay/actions/workflows/docs.yml/badge.svg)](https://codenator81.github.io/relaybay/)

A live board and MCP server for people who run many Claude Code sessions across many
repositories. The sessions work in the Claude desktop app or a terminal and report through MCP
tools; you see **projects → tasks → stages → reports**, who waits for whom and what is left to
accept, in the browser, on the desktop or on your phone.

> **Status: 0.12, early.** relaybay is built for my own workflow first and changes quickly; Windows
> is what it runs on every day, macOS and Linux are beta. Expect rough edges; issues and ideas are
> welcome.

![The relaybay board updating live while sessions report their work](https://raw.githubusercontent.com/Codenator81/relaybay/main/docs/assets/board.gif)

## Why relaybay

- **One board for every session.** Ten repositories, ten Claude Code sessions: the board shows
  which one is working, which one waits for you and what it did, without opening each chat.
- **The desktop app talks, the board keeps the record.** Your agents run where they run best,
  in the Claude desktop app or a terminal; relaybay holds what they asked, were told and were
  allowed to do, and one click takes you from a card to its session.
- **Accept the work by eye.** Agents write a checklist of what to check and attach screenshots;
  you accept or reject step by step, and your comments reach the agent in its next turn.
- **Local and plain.** One process, SQLite, bound to `127.0.0.1`, token-protected, no telemetry;
  an installer for Windows, macOS and Linux, or `uvx relaybay` from the command line.

### The case of the missing "yes"

Tuesday, 6 p.m. Eleven sessions open in the desktop app, each in its own project. One of them asked
a question at noon and has been waiting ever since. Which one? The chat list says "idle" eleven
times. The coordinator session has the answer, but only the first lines of each report, and it is
retelling them from memory. A push went out that nobody remembers approving. A plan was accepted
and the session that wrote it never heard.

The suspects: too many chats, too few witnesses. The desktop app is a fine room for one
conversation; Projects keep the files of one job together. Neither keeps the record of what
eleven agents asked, were told and were allowed to do.

relaybay is that record, kept next to the desktop app rather than instead of it. Every task is
a card that says who it waits on, every question has a default and lands in one Inbox, a push
can wait for a button on the board, and every report lands in full. The talk with the agent
stays in its chat, one click away from its card. Case closed.

## Quick start

```bash
uv tool install relaybay      # or: pipx install relaybay  ·  or run it once: uvx relaybay
relaybay serve                # prints the board's login link and the MCP URL
relaybay setup                # shows how it connects Claude Code (then --apply --expect <hash>)
```

Just looking? `relaybay demo --home ./relaybay-demo` fills a folder with two made-up projects, then
`relaybay serve --home ./relaybay-demo --port 8766` shows them.

Open the login link once; the browser keeps a cookie. `relaybay token` prints the token again with
the `claude mcp add …` command for Claude Code. Docker, Windows/macOS/Linux details and a procedure
your coding agent can follow for you:
[Install](https://codenator81.github.io/relaybay/getting-started/install/) ·
[Install with your coding agent](https://codenator81.github.io/relaybay/getting-started/agent-install/).
Something off? `relaybay doctor`.

## Install

**The desktop program** (a tray icon, the board in a window, the server inside, start at login)
comes as an installer on each [release](https://github.com/Codenator81/relaybay/releases/latest).
The installers are not signed with a certificate, so the OS warns once:

- **Windows** (x64): run `relaybay-<version>-windows-x64-setup.exe`. It installs for your user only,
  without admin rights, into `%LOCALAPPDATA%\Programs\relaybay`. SmartScreen says "Windows protected
  your PC": click **More info**, then **Run anyway**.
- **macOS** (Apple silicon, beta): open `relaybay-<version>-macos-arm64.dmg` and drag relaybay to
  Applications. The first start is blocked: System Settings → Privacy & Security → **Open Anyway**
  (macOS 15 no longer offers right-click → Open), or run
  `xattr -dr com.apple.quarantine /Applications/relaybay.app`.
- **Linux** (amd64 `.deb`, beta): `sudo apt install ./relaybay_<version>_amd64.deb`. A tray icon and
  the board in your browser (no window); GNOME needs the AppIndicator extension for the tray.

Then connect Claude Code from the installed program: `relaybay setup`, then
`relaybay setup --apply --expect <hash>` (or Settings → Reconnect Claude Code in the program).
Check the files with `SHA256SUMS.txt` from the same release if you like.

**The command line** (any OS, Python 3.12+): `uv tool install relaybay`, `pipx install relaybay`,
`uvx relaybay`, or the Docker image `ghcr.io/codenator81/relaybay`. Details:
[Install](https://codenator81.github.io/relaybay/getting-started/install/); a server in Docker with the
program as its client:
[how-to](https://codenator81.github.io/relaybay/how-to/docker-server-with-desktop-client/). In Docker
the day time log's day is UTC unless you set `TZ` (for example `-e TZ=Europe/Berlin`).

**Documentation:** [codenator81.github.io/relaybay](https://codenator81.github.io/relaybay/) ·
[Specification](docs/SPEC.md) (how it behaves now) · [Roadmap](docs/ROADMAP.md) ·
[Architecture](docs/architecture.md)

## Features

- **Board** — projects with per-stage counts; per project, columns `plan → dev → review → test → live → done` on two pages
  with cards showing only the essentials: key, areas, tracker badge, an "open in desktop" icon when a
  desktop session works on the task, title, waiting-on person, branch and the next step (a
  Compact toggle leaves key, tracker, title and who it waits on, with a chevron per card). Drag
  cards to set their order in a column or to move them to another stage (or use the card's ⋯ menu
  from the keyboard or a phone). Click a card to open the task in a dialog over the live board (its own URL,
  `/p/<project>?task=<key>`, full screen on a phone): description and progress in full, reports,
  session history, "Open in desktop", unbinding the session and editing the task. Each task also has
  a page of its own (`/t/<key>`). Live updates over Server-Sent Events, catch-up after sleep or a
  dropped connection, a stage tab bar on narrow screens; ← / → switch the two board pages.
- **The card and its session** — a card worked by a desktop or terminal session shows the
  session's state in large letters (working, idle, waits for you, ended) with **Open** as its main
  button: a desktop session opens in the desktop app, an ended terminal session resumes in a new
  terminal window on this machine, a live terminal session is not opened. Then come the last
  report and the comment thread. A card without a session gives **Copy the brief**: the text to
  paste into a new session, which then binds itself to the card. The everyday loop:
  [Work a card with a session](https://codenator81.github.io/relaybay/how-to/work-a-card/).
- **A card holds the whole task** — plan, progress, decisions, reports, deploy notes with a done
  mark, cards it is blocked by (a chip until they are live), a worktree per repository and a
  cancellation reason; with two or more cards in test, a merge order with warnings for a shared
  repository. A card's change to the spec is written first as a change document `spec-<card>`,
  and the sections it changes carry a `changing on <stage>` mark until it is merged:
  [Coordinator and agents workflow](https://codenator81.github.io/relaybay/how-to/coordinator-workflow/).
- **Areas** — a card can name the parts of its project it belongs to ("web shop", "api"; one or
  several), from a list per project that grows from use; each area shows as a coloured chip, and the
  board filters by any of them.
- **Repositories and "Open in VS Code"** — a project lists its repositories (the project's Settings, or
  `project_upsert(repos=…)`); each card shows the ones the task touches with its pull requests and
  an "Open in VS Code" link, linked by agents (`task_update(repos=…, prs=…)`) or by the hooks from
  the folder a bound session works in.
- **Quick switcher and saved filters** — Ctrl+K (Cmd+K on macOS) finds any task, project or
  session by a few letters; board filters by stage, area, waiting-on and session stay in the URL and can
  be saved as chips on the board and a submenu of Board in the sidebar.
- **Review** — agents write what you should check by eye as a checklist and attach screenshots
  (`review_steps_set`, `attach_file`); you accept or reject each step in the task's Review tab,
  look at screenshots full screen, draw on them and drop numbered pins for the agent, paste your
  own with Ctrl+V, and each decision reaches the
  agent as a comment. Tasks waiting for acceptance are in the Inbox, marked "to accept"; an optional
  browser notification (Settings → Notifications) says when one arrives, and the desktop program's
  tray says it with no tab open. How agents make
  screenshot files: [Screenshots for review](https://codenator81.github.io/relaybay/how-to/screenshots-for-review/).
- **Next step that keeps up** — sessions pass the next step and who acts next together with a
  stage change or a report; a next step left over from before the last stage change shows muted
  and marked "stale".
- **Done column and archive** — the `done` column shows tasks closed in the last
  `done_window_days` (default 7); older ones are archived and come back with "Show archived" or a
  search by key or title (`/p/<project>?archived=1`, `?q=…`); "Show archived" lists them in
  an **Archive** column after done, newest archived first. **Archive** on a done card sends it
  there at once, **Back from the archive** brings it back for another window. Done cards hide
  "waiting on" and the next step. A card archived by hand more than `archive_purge_days` ago
  (default 30, 0 never) is deleted by relaybay, and an archived project can be deleted on request
  (**Delete project**, or `project_delete` for coordinators); each deletion writes an export to
  `deleted/` in the data folder first.
- **External tracker mark** — a task can carry its issue in any tracker (tracker name, issue key,
  optional link) and a "work log entered" mark. The card shows the issue as a badge at the top (a
  link when a URL is set, ✓ once logged). With `require_tracker_log = true` a done task without
  the mark shows "not logged" and stays out of the archive until it is marked. Every issue key a
  task has had is kept in its tracker history (task dialog, `/t/<key>`, `task_get`), and new work
  on a logged task (a report, a progress change, a move back from `live` or `done`) clears the
  mark again, so it always means "the log covers everything done".
- **Day time log** — mark when work starts, switches to another card (of any project) or a free
  label such as "call", and pauses; `/` shows the day as a strip coloured by project with the day's
  total, per-project totals, what runs now and the spans left unclosed, the cards show "now" or
  "today", the task its time today, in total and in the tracker. The coordinator marks it with
  `timelog_mark` (or the board's "Working on this now"), corrects it with `timelog_fix` and records
  the minutes entered in the tracker with `worklog_add`. The day is the server machine's local date:
  [Keep the day's time log](https://codenator81.github.io/relaybay/how-to/day-time-log/).
- **Comments to agents** — write a comment on a task (dialog or task page) and the agent of the
  bound session gets it through its hooks with its next prompt or tool call; the thread shows
  "sent / delivered / read" live, `Stop` reminds the agent (at most twice) until it acknowledges,
  and agents answer with `comment_add` (their replies land in your Inbox). A comment not
  delivered yet says why (no session bound, the session ended, its hooks not linked yet, or the
  session idle with the wake-up hook off), and the Inbox lists those waiting over an hour. An opt-in
  wake-up hook (`relaybay setup --apply --wake`, Claude Code 2.1.309+) wakes an idle session for a new
  comment or your acceptance of its plan.
- **Backlog** — findings and ideas of sessions and reviews wait on the backlog until you plan
  them; **To plan** turns an item into a task.
- **Guard and live journal** — hosts and access stay in each project's own notes (the Stands &
  access page was removed in 0.15). Environments stored before 0.15 still drive the `PreToolUse`
  guard, which warns about or blocks a command aimed at an environment its level forbids — a
  safety net against mistakes, not a sandbox — and every agent tool call that touches live lands
  in a journal (the Audit page, with filters). A **No live now** switch on a session denies it any
  touch of live at its next tool call.
- **Policy as data** — the levels, the guard and the secret checks come from a policy, not from
  the code: a preset (`default`, `strict`, `trusted`), an optional `policy.json` in the data
  directory and project or environment layers, each value showing which layer set it (Settings →
  Policy, `policy_get`). A trusted machine can give agents full access with the guard only
  journaling and keep harmless test passwords on local and test stands (masked, not sent to agents
  unless you say so, never on live). Agents propose changes with `policy_propose`.
- **Docs & rules** — per project, versioned documents (spec, status, task notes, runbooks) with
  section anchors and diffs, edited on the board or by agents, linked from tasks down to a section,
  or pointing at the repository they live in; decisions that supersede each other instead of being deleted, memory notes
  and blocks agents keep for the next session, full-text search over all of it, and the rules.
- **Plan and checkpoints** — agents write the task's plan (`plan_set`) and mark each step done
  with one line, `as planned` or `deviation: why`; you accept the plan in the task's Plan tab,
  deviations stand out on the card, and the agent's own Claude Code todo shows under the current
  step. By default a move to `dev` needs an accepted plan unless the task is size `S`. The plan
  stays alive: work added after a report is a new step (`plan_step_add`, the acceptance kept) and
  takes the task back to `dev`; a step can go in at a position or move (`plan_step_move`) without
  losing its status or the acceptance.
- **MCP server** — Streamable HTTP at `/mcp` in the same process: create and update tasks, change
  stages, keep a task's description and progress summary current, add reports and decisions, bind
  and unbind sessions, get a markdown snapshot of a project. A plain session name never replaces a
  task's desktop session binding: it becomes that session's alias. `task_update` takes any task
  fields as one JSON object (`fields`), so clients with an older tool schema can still set new fields.
- **Working rules** — the server tells every connected session how to work with the board (MCP
  instructions: read the snapshot, pick a task, keep next step / waiting on / progress current,
  report as `state · size · gist`) and serves the rules as data: report format, what a stage move
  needs (by default an accepted plan before `dev` unless the task is size `S`, a report before
  `test`, `progress` before `done`), a description template and
  free-text guidance. Global rules come from `config.toml`, a project can override them; agents read
  them through `rules_get` or `relaybay://rules/<project>`, and `project_snapshot` starts with the
  rules version. Rules are versioned: agents change them with `rules_propose` and the owner accepts or
  rolls back in Settings → Rules. A stage move that misses a rule succeeds with a warning (or is refused with
  `rules_mode = "strict"`), in MCP responses and on the board.
- **Questions to you** — an agent asks with `question_ask`, always with a default; the question
  shows in your Inbox and on the card (a blocking one also in the tray), and only your answer on
  the board closes it. Your answer reaches the session as an owner comment through its hooks.
  A non-blocking question closes with its
  default at its deadline. "Look at this" questions carry the URL of a screen the agent brought up
  and the test account's name, never a password.
- **Approvals** — a session's push, PR merge or change on a stand waits for your **Approve** on the
  board: the guard denies the call and opens a request (or the agent asks with
  `approval_request`), the request shows in your Inbox, on the card and in the tray, and your
  decision reaches the agent as an owner comment. One approval allows one
  matching call, run alone, and a push approval names its branch. What needs one is policy data
  per project (`approvals`; desktop sessions only with `approvals.desktop`); a change on live
  always does.
- **Desktop program** — an installer per OS puts relaybay in the tray with the board in its own
  window (on Linux in the browser) and the server inside: start at login, Restart server and Logs
  in the tray menu, a daily update check with **Update to X.Y.Z** that downloads and checks the
  release's installer, a backup of the data before a new version migrates it, and an external
  server mode that makes the program and the CLI clients of a relaybay running elsewhere (for
  example in Docker).
- **Local and private** — one process, SQLite, binds to `127.0.0.1`, token-protected, no telemetry,
  no CDN. The only outbound calls are a daily check of the latest GitHub release (a line in the
  Inbox, or a dot on the tray icon, when a newer one is out) and, when you click Update in the
  program, the download of that release's installer. `update_check = false` turns the check off:
  in `config.toml` for the server, in `desktop.toml` for the program.

## Bring your markdown

Briefs, a task registry, task notes and memory notes in markdown files come over with a dry run first,
and go back out for git history and backup: [import and export](https://codenator81.github.io/relaybay/how-to/markdown-import-export/).

```bash
relaybay import ./notes                               # the plan and its hash; writes nothing
relaybay import ./notes --apply --expect <hash>       # write exactly that plan
relaybay export ./notes --apply                       # the board back to the same layout
```

## Connect Claude Code

```bash
claude mcp add --transport http --scope user relaybay http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer <token>"
```

`user` scope adds relaybay once for all repositories. See
[docs/connect-claude-code.md](docs/connect-claude-code.md) for `.mcp.json` and a short instruction
snippet for your project's `CLAUDE.md` / `AGENTS.md` that tells the agent when to call the tools. A
coordinator and its agents can connect to role endpoints (`/mcp/agent`, `/mcp/coordinator`,
`/mcp/reader`) that list only the tools of their role: [Tool sets by
role](docs/connect-claude-code.md#tool-sets-by-role).

### Live session status (hooks)

```bash
relaybay setup                         # what it found, the exact diff and its hash
relaybay setup --apply --expect <hash> # adds relaybay's hooks to ~/.claude/settings.json
relaybay setup --check                 # end-to-end check, one ok/FAIL line per item
```

The hooks let the board show whether each session is working, waiting for you, idle or gone,
unbind a session from its task when it ends, and hand your comments to the agent of the task's
session. Setup adds only its own entries (other hooks stay as
they are), never writes the token into the file, and `--remove` takes them out again. The same plan
and buttons are on the board under **Settings → Integrations**. Hooks stay silent when relaybay is not
running. Details: [docs/connect-claude-code.md](docs/connect-claude-code.md#3-live-session-status-hooks).

### Schema changes and long-running sessions

A Claude Code session keeps the parameter schema of a tool it already loaded, even after relaybay
restarts and the client reconnects: new tools appear, but new parameters of an existing tool do
not. Use `task_update(task, fields={...})` for fields your client does not know yet (the allowed
names are at the end of `task_get` and in `relaybay://schema/task`), or refresh the schemas by
reconnecting the server in the client (`/mcp` in the CLI) or starting a new session. See
[docs/mcp-tools.md](docs/mcp-tools.md#schema-changes-and-long-running-sessions). Within a contract version a
release only adds to the MCP tools; a replaced tool or parameter is removed in the release that
replaces it, which raises the contract version ([contract](docs/mcp-tools.md#contract)).
The tool reference is in [docs/mcp-tools.md](docs/mcp-tools.md).

## Configuration

Settings come from defaults, then `config.toml` in the data directory, then `RELAYBAY_*` environment
variables, then command-line flags.

| Setting | Default | Env | Flag |
|---|---|---|---|
| data directory | `data_dir` in the desktop program's `desktop.toml`, else the per-user data dir (`platformdirs`) | `RELAYBAY_HOME` | `--home` |
| bind address | `127.0.0.1` | `RELAYBAY_HOST` | `--host` |
| port | `8765` | `RELAYBAY_PORT` | `--port` |
| extra allowed Host names | none | `RELAYBAY_ALLOWED_HOSTS` (comma-separated) | — |
| desktop session link | `claude://claude.ai/epitaxy/{id}` | `RELAYBAY_DESKTOP_LINK_TEMPLATE` | — |
| days a done task stays in the done column | `7` | `RELAYBAY_DONE_WINDOW_DAYS` | — |
| keep done tasks without the tracker work log on the board | `false` | `RELAYBAY_REQUIRE_TRACKER_LOG` | — |
| what a stage move that misses a rule does: `warn` or `strict` | `warn` | `RELAYBAY_RULES_MODE` | — |
| `waiting_on` names that mean you (listed in the Inbox) | `owner`, `me`, `you` | `RELAYBAY_OWNER_NAMES` (comma-separated) | — |
| the global policy file ([policy reference](https://codenator81.github.io/relaybay/reference/policy/)) | `policy.json` in the data directory | `RELAYBAY_POLICY_FILE` | — |
| legacy: the guard mode (`off`, `log`, `warn`, `block`), a layer under the policy file | from the policy (`warn`) | `RELAYBAY_GUARD_MODE` | — |
| legacy: agents' level per environment kind (`[permission_defaults]`), a layer under the policy file | from the policy (local `full`, test `full`, live `read`) | — | — |
| folder with Claude Code's `.claude/` and `.claude.json` (setup, Integrations) | your home directory | `RELAYBAY_CLAUDE_HOME` | `--claude-home` |
| extra folders `attach_file` may read screenshots from (besides the project repository and the temp folder) | none | `RELAYBAY_ATTACHMENT_ROOTS` (comma-separated) | — |
| largest screenshot / screenshots per task, MB | `10` / `200` | `RELAYBAY_ATTACHMENTS_MAX_MB` / `RELAYBAY_ATTACHMENTS_TASK_MAX_MB` | — |
| the server's update check of the latest GitHub release (`update_check`) | `true` | `RELAYBAY_UPDATE_CHECK` | — |
| hours between update checks (`update_check_hours`) | `24` | `RELAYBAY_UPDATE_CHECK_HOURS` | — |
| backups kept in `backups/`, one taken when a new version starts (`backup_keep`; `0` takes none) | `5` | `RELAYBAY_BACKUP_KEEP` | — |

The data directory holds `relaybay.sqlite`, the `token` file, `attachments/` (screenshots),
`backups/` (taken when a new version starts), `last_version` (the version that last started it),
`logs/` (the desktop program's log), the optional `config.toml` and the optional
`policy.json` (what agents may do; see
[Full access on a trusted local machine](https://codenator81.github.io/relaybay/how-to/trusted-machine/)
for an example):

```toml
port = 8765
allowed_hosts = ["my-laptop.lan"]   # needed only when you bind to a LAN address
board_url = "http://my-laptop.lan:8765"  # links MCP answers give; default: http://<host>:<port>
desktop_link_template = "claude://claude.ai/epitaxy/{id}"  # {id} = desktop session id (local_…)
done_window_days = 7                # older done tasks are archived
archive_purge_days = 30             # tasks archived by hand are deleted after this many days (export first); 0 never
require_tracker_log = false         # true: done tasks without the tracker work log stay and show "not logged"
owner_names = ["owner", "me"]       # waiting_on values listed in the Inbox
rules_mode = "warn"                 # "strict": a stage move or report that misses a rule is refused
coordinators = []                   # coordinator sessions: rules_update, archive; set, it switches on coordinator mode (not access control)

[stages.labels]                     # display names; the stage keys stay plan/dev/review/test/live/done
dev = "in progress"
done = "shipped"

[reports.labels]                    # report badges: inspected/changed/verified/committed/pushed/blocked, S/M/L
verified = "checked"

[reports.hints]                     # badge tooltips
M = "medium change"

[rules]                             # global working rules, merged over the built-in defaults; a change makes a new version
guidance = "Ask the owner before anything goes live."
description_template = "Goal:\nWhy:\nDone when:"

[rules.report_format]               # states/sizes: a subset of the built-in ones
sizes = ["S", "M", "L"]

[rules.stage_requirements]          # per target stage; a list replaces the default, [] drops it
test = [{ kind = "report_since_stage_change" }]
done = [{ kind = "field_present", field = "progress" }]
```

A rules error in `config.toml` (unknown key, stage, rule kind or field) stops `relaybay serve`
with a message that names the key. A broken project override never stops the server: it is
logged, the project falls back to the global rules, and `rules_get` and `project_snapshot` say
"project override ignored: <error>". Project overrides and the merge rules are described in
[docs/mcp-tools.md](docs/mcp-tools.md#working-rules).

`relaybay token --rotate` creates a new token; restart the server and update the Claude Code entry.

`relaybay token --read-only` issues a second token for agents that should only read the board
(Codex CLI and other MCP clients): it runs the read tools over MCP and nothing else
([Other agents](https://codenator81.github.io/relaybay/connect-claude-code/#other-agents-codex-cli)).

### Troubleshooting: "token not valid"

Each data folder has its own token. `relaybay serve` prints the folder it uses (`Data folder: …`);
run `relaybay token` with the same `--home` (or `RELAYBAY_HOME`). `relaybay token` prints its folder
and warns when the server on the port uses a different token (another folder, or a rotation without
a restart). After `relaybay token --rotate`, restart the server. `relaybay doctor` checks this and
everything else in one command ([troubleshooting](https://codenator81.github.io/relaybay/how-to/troubleshooting/)).

## Roadmap

- **0.1.0** — board, MCP tools, working rules, hooks and `relaybay setup`, packaging
  (`uv tool install`, `uvx`, `pipx`, Docker), `relaybay doctor`, docs site, demo workspace.
- **0.2.0** — sidebar navigation and Inbox, comments to agents, project environments and access,
  policy as data.
- **0.3.0** — review checklist with screenshots, memory and documents.
- **0.4.0** — rules versioning, screenshot annotations, documents on the board.
- **0.5.0** — the backlog.
- **0.6.0** — the desktop program: installers, tray, window, autostart, updates.
- **0.6.1** — desktop fixes: the program follows the machine's theme, the window keeps its state.
- **0.9 to 0.11, agents inside** — runs of your own `claude` on a card, a terminal tab and a
  coordinator run were tried and removed in 0.12: the desktop app is the better place to talk
  to an agent. Questions, approvals and `verified` marks stayed.
- **0.12.0, the board with the desktop** — areas on cards, the card and its session, Copy the
  brief.
- **0.14 to 0.16, project knowledge** — large specs read in parts, file documents written through
  relaybay, board links in MCP answers, card fields for deploys and blockers, a merge order,
  change documents per card.
- **0.17.0, coordinator and agents** — tool sets by role, coordinator mode, findings and questions
  in reports, the day time log across projects, approvals in sight on the card.
- **0.18.0, MCP contract 3** — replaced tools removed at once (no deprecation period while
  there are no outside users), `task_create` takes `size`, All boards ordered by last activity.
- **0.18.1, the card reads at a glance** — unread agent replies as a chip on the card, the git
  icon inside the branch chip, `llms-full.txt` for AI tools, a CHANGELOG check in CI.
- **0.19.0, several areas per card** — a card carries a list of areas, the board, saved filters
  and MCP filter by any of them; saved filters sit under Board in the sidebar.
- **0.19.1, a one-row board header** — the filters behind one Filters button, chosen areas as
  coloured chips with a cross, the card form's areas as a tag input.
- **0.19.2, safe section writes** — a section write that would drop the sections under it is
  refused; a launch binds the card on its prompt's first line; session identity fixes.
- **0.19.3, long plans** — a card plan holds up to 500 steps; a longer one is refused whole,
  never cut.
- **0.20.0, step order** — a plan step goes in at a position or moves (`plan_step_move`) on an
  accepted plan without re-acceptance; statuses and checkpoints are kept.
- **0.21.0, read-only token** — a second token for other agents (Codex CLI) that only reads the
  board over MCP; every write is refused in the server.
- **1.0** — a stable MCP contract, complete documentation, a migration path, tested on three
  operating systems.

Details and status: [docs/ROADMAP.md](docs/ROADMAP.md). Designs of upcoming steps are in
[docs/design/](docs/design/index.md), decisions in [docs/adr/](docs/adr/). relaybay sends no
telemetry.

## Contributing and feedback

- Questions, ideas, show and tell: [Discussions](https://github.com/Codenator81/relaybay/discussions).
- Bugs and feature requests: [issues](https://github.com/Codenator81/relaybay/issues/new/choose)
  (include `relaybay doctor` output for bugs).
- Security problems: report privately, see [SECURITY.md](SECURITY.md).
- Code: [CONTRIBUTING.md](CONTRIBUTING.md); AI coding tools: [AGENTS.md](AGENTS.md). Everyone
  follows the [Code of Conduct](CODE_OF_CONDUCT.md); how decisions are made:
  [GOVERNANCE.md](GOVERNANCE.md).

## License

[MIT](LICENSE)
