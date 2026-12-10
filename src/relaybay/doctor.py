"""`relaybay doctor`: everything an agent needs to know when the setup misbehaves, read-only.

Shares the server and Claude Code checks with `relaybay setup --check`; unlike it, it never
creates the token, and it reports the Claude Code files even when the server is down.
"""

import json
import os
import platform
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import OpenerDirector, ProxyHandler, build_opener

from relaybay import hook_client, install
from relaybay.config import Settings
from relaybay.domain.rules import Rules
from relaybay.machine_setup import (
    MIN_CLAUDE_CODE_VERSION,
    Check,
    Detection,
    claude_paths,
    config_checks,
    detect,
    hook_program_check,
    run_quiet,
    server_checks,
)
from relaybay.security import same_secret, token_id

MIN_PYTHON = (3, 12)
SPOOL_LATE = timedelta(minutes=10)  # spooled events older than this: the server stays away


def _version_text(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def _claude_check(found: Detection) -> Check:
    name = "Claude Code"
    minimum = _version_text(MIN_CLAUDE_CODE_VERSION)
    if not found.claude_path:
        return Check(False, name, "claude not found on PATH; install Claude Code first")
    version = found.version_tuple
    if version is None:
        reason = found.claude_version or found.version_error or "no output"
        return Check(False, name, f"{found.claude_path}: version unknown ({reason})")
    detail = f"{_version_text(version)} at {found.claude_path} (minimum supported {minimum})"
    return Check(version >= MIN_CLAUDE_CODE_VERSION, name, detail)


def _data_dir_check(settings: Settings) -> Check:
    home = settings.home
    if not home.is_dir():
        detail = f"{home} does not exist yet; 'relaybay serve' creates it"
        return Check(False, "data folder", detail)
    if not os.access(home, os.W_OK):
        return Check(False, "data folder", f"{home} is not writable")
    config = "config.toml loaded" if settings.config_path.is_file() else "no config.toml"
    return Check(True, "data folder", f"{home} (writable, {config})")


def _token_check(settings: Settings) -> tuple[Check, str | None]:
    path = settings.token_path
    if settings.external_url:
        # desktop.toml points at an external server: its token is a saved copy.
        fix = "save the server's token with 'relaybay desktop config --token-file <file>'"
        missing, empty = fix, fix
    else:
        missing, empty = "'relaybay serve' creates it", "run 'relaybay token --rotate'"
    if not path.is_file():
        return Check(False, "token file", f"{path} missing; {missing}"), None
    token = path.read_text(encoding="utf-8").strip()
    if not token:
        return Check(False, "token file", f"{path} is empty; {empty}"), None
    if os.name == "posix" and path.stat().st_mode & 0o077:
        return Check(False, "token file", f"{path} is readable by others; chmod 600 it"), token
    return Check(True, "token file", f"{path} (private)"), token


def _read_token_check(settings: Settings, full: str | None, health: dict[str, Any] | None) -> Check:
    """The optional read-only token: its file, and whether the running server loaded it."""
    name = "read-only token"
    if settings.external_url:
        return Check(True, name, "the external server's own; not checked here")
    path = settings.read_token_path
    running = health.get("read_token_id") if health is not None else None
    if not path.is_file():
        if running is not None:
            detail = f"{path} was deleted, but the server still accepts it: restart the server"
            return Check(False, name, detail)
        return Check(True, name, "not issued (optional; 'relaybay token --read-only' issues it)")
    read = path.read_text(encoding="utf-8").strip()
    if not read:
        return Check(False, name, f"{path} is empty; run 'relaybay token --read-only --rotate'")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        return Check(False, name, f"{path} is readable by others; chmod 600 it")
    if full is not None and same_secret(read, full):
        detail = (
            f"{path} holds the full token and is ignored; run 'relaybay token --read-only --rotate'"
        )
        return Check(False, name, detail)
    if health is not None and running != token_id(read):
        detail = (
            f"{path} is not the one the server uses (rotated or issued without a restart);"
            " restart the server"
        )
        return Check(False, name, detail)
    return Check(True, name, f"{path} (private)")


def _healthz(opener: OpenerDirector, base_url: str) -> dict[str, Any] | None:
    try:
        with opener.open(f"{base_url}/healthz", timeout=5) as response:
            data = json.load(response)
    except (URLError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _rules_check(settings: Settings, health: dict[str, Any] | None) -> Check:
    local = Rules(settings.rules, mode=settings.rules_mode).hash
    detail = f"{local} ({settings.rules_mode} mode, from the settings)"
    if health is None:
        return Check(True, "rules hash", detail + "; server not reachable to compare")
    running = health.get("rules_hash")
    if running == local:
        return Check(True, "rules hash", detail + ", the server uses the same")
    if running is None:
        version = health.get("version", "unknown")
        return Check(True, "rules hash", detail + f"; server {version} does not report one")
    return Check(
        False,
        "rules hash",
        f"{local} in the settings, but the server runs with {running}: restart 'relaybay serve'"
        " after editing config.toml",
    )


HOME_SOURCES = {
    "flag": "--home",
    "environment": "RELAYBAY_HOME",
    "desktop.toml": "data_dir in desktop.toml",
    "default": "the per-user data folder (no --home, RELAYBAY_HOME or desktop.toml data_dir)",
}


def _install_check() -> Check:
    where = f"{install.install_kind()} at {install.install_path()}"
    problem = install.location_problem()
    if problem:
        return Check(False, "install", f"{where}: {problem}")
    return Check(True, "install", f"{where} (stable location)")


def _server_mode_check(settings: Settings) -> Check:
    if settings.external_url:
        return Check(True, "server mode", f"external {settings.external_url} (desktop.toml)")
    return Check(True, "server mode", f"embedded ({settings.base_url})")


def _hook_executable_check(run: Callable[..., Any]) -> Check:
    name = "hook executable"
    executable = install.hook_executable()
    if executable is None:
        python = Path(sys.executable).as_posix()
        detail = f"not a frozen build: hooks run {python} -I -m relaybay.hook_client"
        return Check(True, name, detail)
    if not executable.is_file():
        return Check(False, name, f"{executable} is missing; reinstall relaybay")
    return hook_program_check(str(executable), run, name)


def _desktop_check(environ: Mapping[str, str]) -> Check:
    from relaybay.desktop.autostart import Autostart
    from relaybay.desktop.settings import config_dir, settings_path

    path = settings_path(config_dir(environ))
    file = str(path) if path.is_file() else f"{path} (not written yet)"
    try:
        entry = Autostart()
        autostart = f"on ({entry.location()})" if entry.is_enabled() else "off"
    except (OSError, ValueError, KeyError) as exc:
        # A broken LaunchAgent plist (macOS) is reported here, never a doctor crash.
        autostart = f"unknown ({exc!r})"
    return Check(True, "desktop", f"start at login {autostart}; settings {file}")


def _desktop_start_check(environ: Mapping[str, str]) -> Check:
    """The program's last start from its start journal: read after a login it did not survive,
    without opening files."""
    from relaybay.desktop import start_journal
    from relaybay.desktop.settings import config_dir

    name = "desktop start"
    path = start_journal.journal_path(config_dir(environ))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return Check(True, name, f"no start journal yet ({path})")
    except OSError as exc:
        return Check(False, name, f"{path} cannot be read: {exc}")
    last = start_journal.last_start(text)
    if last is None:
        return Check(True, name, f"no start in {path}")
    outcome = "; ".join(last.outcomes) or "nothing after the start line"
    return Check(not last.failed, name, f"{last.time} {last.start} -> {outcome} ({path})")


def _hook_spool_check(environ: Mapping[str, str], now: datetime | None = None) -> Check:
    """Hook events the forwarder could not deliver yet; red once the oldest waits too long."""
    from relaybay.desktop.settings import config_dir

    name = "hook spool"
    # The folder the forwarder works out without platformdirs (hook_client.config_folder).
    path = config_dir(environ) / hook_client.SPOOL_FILE
    try:
        files = [path] if path.exists() else []
        data = b"".join(f.read_bytes() for f in files + hook_client.spool_parts(path))
    except OSError as exc:
        return Check(False, name, f"{path} cannot be read: {exc}")
    lines = [line for line in data.splitlines() if line.strip()]
    if not lines:
        return Check(True, name, f"empty ({path})")
    count = f"{len(lines)} event{'s' if len(lines) != 1 else ''}"
    try:
        first = json.loads(lines[0]).get(hook_client.SPOOLED_FIELD)
        oldest = datetime.fromisoformat(first)
    except (ValueError, TypeError, AttributeError):
        return Check(False, name, f"{count} waiting, the oldest unreadable ({path})")
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    late = (now or datetime.now(UTC)) - oldest > SPOOL_LATE
    since = oldest.astimezone().isoformat(timespec="seconds")
    detail = f"{count} waiting since {since} ({path})"
    if late:
        detail += "; the next hook event that reaches the server sends them"
    return Check(not late, name, detail)


def _ignored_keys_check(settings: Settings) -> list[Check]:
    """config.toml keys of features removed in 0.12: accepted, named once here."""
    if not settings.ignored_keys:
        return []
    names = ", ".join(settings.ignored_keys)
    return [
        Check(
            True,
            "ignored settings",
            f"{names} in config.toml: removed in 0.12 (runs inside the program, the usage"
            " reader), ignored; delete them when convenient",
        )
    ]


def doctor_checks(
    settings: Settings,
    *,
    detection: Detection | None = None,
    opener: OpenerDirector | None = None,
    environ: Mapping[str, str] = os.environ,
    run: Callable[..., Any] = run_quiet,
) -> list[Check]:
    """All items, each green or red. Reads files and talks to the server; writes nothing."""
    opener = opener or build_opener(ProxyHandler({}))  # localhost: never through a proxy
    found = detection if detection is not None else detect()
    python = sys.version_info[:3]
    checks = [
        Check(True, "relaybay", install.where()),
        _install_check(),
        Check(
            python >= MIN_PYTHON,
            "Python",
            f"{_version_text(python)} (minimum {_version_text(MIN_PYTHON)})",
        ),
        Check(True, "OS", f"{platform.system()} {platform.release()} ({sys.platform})"),
        _data_dir_check(settings),
        Check(True, "data folder source", HOME_SOURCES.get(settings.home_source, "?")),
        _server_mode_check(settings),
        _hook_executable_check(run),
        _desktop_check(environ),
        _desktop_start_check(environ),
        _hook_spool_check(environ),
        *_ignored_keys_check(settings),
    ]
    token_item, token = _token_check(settings)
    checks.append(token_item)
    checks.append(_claude_check(found))
    checks.append(Check(True, "desktop app", found.desktop_app or "not found (optional)"))

    if token is None:
        checks.append(
            Check(False, "relaybay server", f"{settings.base_url}: not checked without a token")
        )
        health = None
    else:
        checks.extend(server_checks(base_url=settings.base_url, token=token, opener=opener))
        health = _healthz(opener, settings.base_url)
    checks.append(_rules_check(settings, health))
    checks.append(_read_token_check(settings, token, health))
    checks.extend(
        config_checks(
            base_url=settings.base_url,
            token=token,
            paths=claude_paths(settings.claude_home),
            environ=environ,
            run=run,
        )
    )
    return checks
