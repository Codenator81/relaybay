"""Token, cookie session, Host/Origin checks and CSRF for a server that listens on localhost."""

import hashlib
import hmac
import logging
import os
import secrets
from pathlib import Path
from urllib.parse import quote, urlsplit

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("relaybay")

COOKIE_NAME = "relaybay_session"
CSRF_FIELD = "csrf_token"

CSP = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none';"
    " frame-ancestors 'none'; form-action 'self'"
)
CSP_HEADER = b"content-security-policy"
SECURITY_HEADERS = [
    (CSP_HEADER, CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    # Not "no-referrer": with it browsers send `Origin: null` on same-origin POSTs.
    (b"referrer-policy", b"same-origin"),
]

TOKEN_PREFIXES = ("/mcp", "/api", "/hooks")
# The middleware marks every MCP request it lets through with the token's access level; the MCP
# guard (mcp_server/server.py `request_access`) reads the mark per request, a missing one as READ.
ACCESS_KEY = "relaybay.access"
FULL = "full"
READ = "read"
# No "token:" in the text: the board's secret filter refuses it when a report quotes the answer.
READ_TOKEN_REFUSED = "The read-only token is accepted on /mcp endpoints for reads only."
READ_TOKEN_NO_CLOSE = "The read-only token cannot close an MCP session; it ends when idle."
PUBLIC_PATHS = ("/healthz", "/login", "/favicon.ico")
PUBLIC_PREFIXES = ("/static/",)
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


# --- token -----------------------------------------------------------------


def _write_private(path: Path, text: str) -> None:
    """Write `text` so the file is never readable by others, not even briefly.

    A temp file is created with mode 0600 (O_EXCL) and renamed over the target; on Windows the mode
    is ignored and the user profile ACL protects the file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)  # explicit, whatever the umask
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def load_or_create_token(path: Path) -> str:
    if path.is_file():
        if os.name == "posix" and path.stat().st_mode & 0o077:
            logger.warning(
                "Token file %s is readable by other users; run 'chmod 600 %s'.", path, path
            )
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    return rotate_token(path)


def load_read_token(path: Path) -> str | None:
    """The read-only token, or None when it was never issued: unlike the full token, serving
    never creates it (`relaybay token --read-only` does)."""
    if not path.is_file():
        return None
    if os.name == "posix" and path.stat().st_mode & 0o077:
        logger.warning("Token file %s is readable by other users; run 'chmod 600 %s'.", path, path)
    return path.read_text(encoding="utf-8").strip() or None


def is_mcp_path(path: str) -> bool:
    """`/mcp` and its role endpoints, not a path that only starts with the same letters."""
    return path == "/mcp" or path.startswith("/mcp/")


def rotate_token(path: Path) -> str:
    token = secrets.token_urlsafe(32)
    _write_private(path, token)
    return token


def _derive(token: str, purpose: str) -> str:
    return hmac.new(token.encode(), purpose.encode(), hashlib.sha256).hexdigest()


def token_id(token: str) -> str:
    """Short public fingerprint of the token: `relaybay token` compares it with the running server
    to catch a different data folder or a rotation without restart. Reveals nothing about it."""
    return _derive(token, "relaybay-token-id")[:12]


def port_cookie(name: str, host: str | None) -> str:
    """Browsers share cookies between the ports of one host, so two servers there would overwrite
    each other's sign-in: the name carries the port the request came to, `relaybay_session_8765`
    (no port in the Host header, as behind a proxy on 80/443: the plain name)."""
    port = (host or "").rpartition(":")[2]
    return f"{name}_{port}" if port.isascii() and port.isdigit() else name


def session_cookie_value(token: str) -> str:
    return _derive(token, "relaybay-session")


def csrf_token(token: str) -> str:
    return _derive(token, "relaybay-csrf")


def same_secret(a: str | None, b: str) -> bool:
    return a is not None and hmac.compare_digest(a.encode(), b.encode())


def is_full_token(read: str, token_path: Path, running_id: str | None = None) -> bool:
    """A read-only token file that holds the full token (copied by hand): the server ignores it,
    and read-only commands must not show it, since it grants every write. `running_id` is the
    running server's `token_id`: after a full rotation without a restart it still accepts the
    old full token, which no longer matches the file."""
    if running_id is not None and hmac.compare_digest(token_id(read), running_id):
        return True
    return token_path.is_file() and same_secret(
        read, token_path.read_text(encoding="utf-8").strip()
    )


# --- Host / Origin ---------------------------------------------------------


def host_name(host_header: str | None) -> str | None:
    """`127.0.0.1:8765` → `127.0.0.1`, `[::1]:8765` → `[::1]`."""
    if not host_header:
        return None
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end > 0 else None
    return host.split(":", 1)[0]


def origin_host(origin: str) -> str | None:
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return host_name(parts.netloc)


class SecurityMiddleware:
    """Pure ASGI so streaming responses (SSE, MCP) pass through untouched."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        allowed_hosts: list[str],
        read_token: str | None = None,
    ) -> None:
        self.app = app
        self.token = token
        self.read_token = read_token
        self.allowed_hosts = set(allowed_hosts)
        self.cookie = session_cookie_value(token)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *SECURITY_HEADERS]
            await send(message)

        rejection = self.check(scope)
        if rejection is not None:
            await rejection(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)

    def check(self, scope: Scope) -> Response | None:
        headers = Headers(scope=scope)
        path: str = scope["path"]
        method: str = scope["method"]

        if host_name(headers.get("host")) not in self.allowed_hosts:
            return PlainTextResponse("Host not allowed", status_code=403)

        origin = headers.get("origin")
        foreign = origin is not None and origin_host(origin) not in self.allowed_hosts
        if foreign and (method not in SAFE_METHODS or path.startswith(TOKEN_PREFIXES)):
            return PlainTextResponse("Origin not allowed", status_code=403)

        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            return None

        bearer = _bearer(headers.get("authorization"))
        if path.startswith(TOKEN_PREFIXES):
            if same_secret(bearer, self.token):
                scope[ACCESS_KEY] = FULL
                return None
            if self.read_token is not None and same_secret(bearer, self.read_token):
                if not is_mcp_path(path):
                    return PlainTextResponse(READ_TOKEN_REFUSED, status_code=403)
                if method == "DELETE":
                    # The SDK ends any session whose id it is given, whoever opened it.
                    return PlainTextResponse(READ_TOKEN_NO_CLOSE, status_code=403)
                scope[ACCESS_KEY] = READ
                return None
            return PlainTextResponse(
                "Missing or invalid token. Send 'Authorization: Bearer <token>';"
                " run 'relaybay token' to see it.",
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        if same_secret(bearer, self.token):
            # A browser never attaches this header on its own, so CSRF does not apply.
            return None
        cookie = _cookie(headers.get("cookie"), port_cookie(COOKIE_NAME, headers.get("host")))
        if not same_secret(cookie, self.cookie):
            if method == "GET" and _wants_page(headers):
                return RedirectResponse(login_url(_path_with_query(scope)), status_code=303)
            return PlainTextResponse(
                "Not signed in. Open the login URL that 'relaybay serve' printed"
                " (or run 'relaybay token').",
                status_code=401,
            )

        if method not in SAFE_METHODS and not same_origin(headers):
            return PlainTextResponse("Cross-origin request refused", status_code=403)
        return None


def _bearer(value: str | None) -> str | None:
    if not value:
        return None
    scheme, _, credential = value.partition(" ")
    return credential.strip() if scheme.lower() == "bearer" else None


def _cookie(header: str | None, name: str) -> str | None:
    if not header:
        return None
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def _wants_page(headers: Headers) -> bool:
    """A top-level browser navigation, not an htmx fragment or an EventSource."""
    return "hx-request" not in headers and "text/html" in headers.get("accept", "")


def _path_with_query(scope: Scope) -> str:
    query = scope.get("query_string", b"").decode("latin-1")
    return scope["path"] + (f"?{query}" if query else "")


def safe_next(value: str | None) -> str:
    """A local path to return to after login; anything else falls back to `/`."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")):
        return "/"
    if value.split("?", 1)[0].rstrip("/") == "/login":
        return "/"
    return value


def login_url(next_path: str) -> str:
    next_path = safe_next(next_path)
    return "/login" if next_path == "/" else f"/login?next={quote(next_path, safe='/')}"


def same_origin(headers: Headers) -> bool:
    origin = headers.get("origin")
    if origin is None:
        return headers.get("sec-fetch-site") == "same-origin"
    return urlsplit(origin).netloc.lower() == (headers.get("host") or "").lower()
