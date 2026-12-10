# ADR-0003: A read-only token for other agents, decided per request

- Status: accepted
- Date: 2026-12-10

## Context

Agents other than Claude Code sessions (Codex CLI, a second vendor's reviewer, another MCP client)
are useful as readers of the board: a review of a card, its plan, decisions and documents. relaybay
had one token, and it grants everything: every MCP tool, the hooks, the `/api` endpoints and the
board. The role endpoints (`/mcp/reader` among them) are tool lists, not permissions: a tool left out
of a list still runs when a client calls it by name. Giving such an agent the token gives it the
writes too.

The MCP SDK runs a stateful Streamable HTTP session in its own task, so a context variable set
while the HTTP request is handled does not reach the tool; every call does carry the HTTP request
that delivered it, with the scope the server's middleware saw. MCP sessions are not tied to a
credential: a request may name a session another token opened.

## Options

1. **What the narrower credential reaches:** (a) the MCP endpoints only; (b) MCP plus the board's
   pages and `/api` reads.
2. **What it may run:** (a) an explicit allow-list of tools, resources and prompts; (b) every tool
   annotated as a read; (c) tools by name prefix (`*_get`, `*_list`).
3. **Where the level is decided:** (a) per HTTP request, from a mark the security middleware sets;
   (b) per MCP session, at `initialize`.
4. **Scope:** (a) one token for every project; (b) tokens scoped to projects.

## Decision

1a, 2a, 3a, 4a.

- **MCP only.** The hooks and `/api` refuse the read-only token with `403`; the board, `/files/<id>`
  and `/login` compare only the full token and so never accept it. The board has no read-only mode,
  and keeping it out avoids a second sign-in path.
- **An explicit allow-list**, the `/mcp/reader` list, plus explicit lists of resources and prompts
  that tests hold equal to what is registered. The READ annotation is a hint for clients, not a
  guarantee: `memory_get` is annotated as a read yet counts reads, and `task_context` is a write
  because of its identity arguments. With a list, a new tool is refused until someone lists it;
  `task_context` is allowed with its identity arguments dropped.
- **Per request, failing closed.** The middleware marks each MCP request it lets through with the
  token's level; the guard in `RoleServer` reads the mark from the request a call came with. A
  request without the mark counts as read-only. A call without any HTTP request is in-process and
  full, which holds while Streamable HTTP is the only transport. Deciding per session would let a
  read-only client reuse a session id opened with the full token. For the same reason a
  `DELETE` (closing a session) with the read-only token is refused: the SDK would end any session
  it is named, whoever opened it.
- **One token, all projects.** Scoping needs a token table, a project check in every allowed tool,
  resource and filter, and a UI; it can come later without changing this decision.

## Consequences

- `relaybay token --read-only [--rotate]` and the desktop program's Settings issue and rotate it in
  `<data dir>/read-token`; the server never creates it and reads it at start, so a new one needs a
  restart. `/healthz` reports its fingerprint (`read_token_id`), which `relaybay doctor` compares.
- The agent reads everything the board holds, report text and desktop session ids included: what
  sessions paste into reports cannot be redacted.
- Refusals name the tool and never quote a token; no answer says "token:" followed by a word, which
  the board's secret filter would refuse when a report quotes it.
- With the full token nothing changes, including a tool called by name outside its endpoint's list.
