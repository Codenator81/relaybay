"""Migration 0066: author, actor and "by" values written as `<hook id> (in <session>)` keep only
the session's name; any other value stays as it is."""

import json
import re
from importlib import resources
from pathlib import Path

from relaybay.db.connection import connect, migrate
from tests.test_migration_0049 import rows

HOOK = "0b7f9c1e-4d2a-4f6b-9a3c-5e8d7f1a2b3c"
# stored value -> value after the migration
CHANGED = {
    f"{HOOK} (in Checkout desk)": "Checkout desk",
    f"{HOOK} (in Fix the cart (UI))": "Fix the cart (UI)",
    # The old writer cut the combined value to the name limit: no closing paren.
    f"{HOOK} (in Checkout desk with a long ti": "Checkout desk with a long ti",
    f"{HOOK} (in Line one\nline two)": "Line one\nline two",
    f"{HOOK.upper()} (in Upper)": "Upper",
}
KEPT = [
    "reviewer (in Checkout desk)",
    f"{HOOK}(in Checkout desk)",
    f"{HOOK} (in )",
    f"x{HOOK} (in Checkout desk)",
    f"{HOOK[:-1]}g (in Checkout desk)",
    f"{HOOK[:8]}{HOOK[9:]}0 (in Checkout desk)",
    HOOK,
    "owner",
]
VALUES = [*CHANGED, *KEPT]
EXPECTED = [*CHANGED.values(), *KEPT]
# The columns the brief names explicitly must stay covered.
MUST = {
    ("question", "asked_by"),
    ("approval", "requested_by"),
    ("task", "waiting_on"),
    ("approval", "decided_by"),
    ("plan_step", "added_by"),
    ("comment", "author"),
    ("report", "author"),
    ("event", "actor"),
    ("tracker_worklog", "actor"),
    ("time_mark", "actor"),
}


def covered() -> dict[str, list[str]]:
    sql = (
        resources.files("relaybay.db")
        .joinpath("migrations/0066_hook_id_authors.sql")
        .read_text(encoding="utf-8")
    )
    found: dict[str, list[str]] = {}
    for table, column in re.findall(r"^UPDATE (\w+) SET (\w+) =", sql, re.MULTILINE):
        if column != "payload":
            found.setdefault(table, []).append(column)
    return found


async def seed(conn, tables: dict[str, list[str]]) -> None:  # type: ignore[no-untyped-def]
    """One row per case in every covered table; the other required columns get filler values
    (constraints off: only the covered columns matter here)."""
    await conn.execute("PRAGMA foreign_keys=OFF")
    await conn.execute("PRAGMA ignore_check_constraints=ON")
    for table, names in tables.items():
        info = await rows(conn, f"PRAGMA table_xinfo({table})")
        for i, value in enumerate(VALUES):
            data: dict[str, object] = {}
            for _cid, name, kind, notnull, default, pk, hidden in info:
                if hidden or (pk and kind.upper() == "INTEGER"):
                    continue
                if name in names:
                    data[name] = value
                elif name == "payload":
                    data[name] = json.dumps({"session": value, "changes": {"waiting_on": value}})
                elif notnull and default is None:
                    data[name] = i + 1 if kind.upper() == "INTEGER" else f"{name}-{i:02d}"
            marks = ", ".join("?" for _ in data)
            await conn.execute(
                f"INSERT INTO {table} ({', '.join(data)}) VALUES ({marks})", list(data.values())
            )
    await conn.commit()
    await conn.execute("PRAGMA ignore_check_constraints=OFF")
    await conn.execute("PRAGMA foreign_keys=ON")


async def test_0066_keeps_only_the_session_name_of_a_hook_id_author(tmp_path: Path) -> None:
    tables = covered()
    assert {(t, c) for t, names in tables.items() for c in names} >= MUST
    conn = await connect(tmp_path / "relaybay.sqlite")
    try:
        assert await migrate(conn, upto=65) == 65
        await seed(conn, tables)
        assert await migrate(conn, upto=66) == 66
        for table, names in tables.items():
            # app_setting has no rowid: its key is the filler, numbered in insert order.
            keys = [r[1] for r in await rows(conn, f"PRAGMA table_info({table})") if r[5]]
            order = ", ".join(keys) or "rowid"
            for column in names:
                found = [
                    r[0] for r in await rows(conn, f"SELECT {column} FROM {table} ORDER BY {order}")
                ]
                assert found == EXPECTED, f"{table}.{column}"
        payloads = [
            json.loads(r[0]) for r in await rows(conn, "SELECT payload FROM event ORDER BY id")
        ]
        assert [p["session"] for p in payloads] == EXPECTED
        assert [p["changes"]["waiting_on"] for p in payloads] == EXPECTED
        assert not await rows(conn, "SELECT name FROM sqlite_temp_master")
    finally:
        await conn.close()
