from pathlib import Path

import pytest

from relaybay import cli
from relaybay.cli import main
from relaybay.security import token_id


@pytest.fixture(autouse=True)
def no_running_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "running_token_id", lambda settings: None)
    monkeypatch.setattr(cli, "running_health", lambda settings: None)


def test_token_prints_token_and_mcp_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["token", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    token = (tmp_path / "token").read_text(encoding="utf-8").strip()
    assert out.splitlines()[0] == token
    assert (
        "claude mcp add --transport http --scope user relaybay http://127.0.0.1:8765/mcp"
        f' --header "Authorization: Bearer {token}"'
    ) in out

    assert main(["token", "--home", str(tmp_path), "--rotate"]) == 0
    rotated = (tmp_path / "token").read_text(encoding="utf-8").strip()
    assert rotated != token and rotated in capsys.readouterr().out


def test_token_shows_data_folder_and_warns_on_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main(["token", "--home", str(tmp_path)])
    capsys.readouterr()
    same = token_id((tmp_path / "token").read_text(encoding="utf-8").strip())
    monkeypatch.setattr(cli, "running_token_id", lambda settings: same)
    assert main(["token", "--home", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert f"Data folder: {tmp_path.resolve()}" in captured.out
    assert "WARNING" not in captured.err

    monkeypatch.setattr(cli, "running_token_id", lambda settings: "0123456789ab")
    assert main(["token", "--home", str(tmp_path)]) == 0
    assert "uses a different token" in capsys.readouterr().err


def test_read_only_token_is_issued_shown_and_rotated_apart_from_the_full_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["token", "--home", str(tmp_path)]) == 0
    full = (tmp_path / "token").read_bytes()
    capsys.readouterr()

    assert main(["token", "--read-only", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    read = (tmp_path / "read-token").read_text(encoding="utf-8").strip()
    first_line_is_it = out.splitlines()[0] == read
    assert first_line_is_it and (tmp_path / "token").read_bytes() == full
    assert "[mcp_servers.relaybay]" in out
    assert 'url = "http://127.0.0.1:8765/mcp/reader"' in out
    assert 'bearer_token_env_var = "RELAYBAY_READ_TOKEN"' in out
    assert "/login" not in out and "claude mcp add" not in out
    assert "restart the server" in out  # just issued

    assert main(["token", "--read-only", "--home", str(tmp_path)]) == 0
    again = capsys.readouterr().out
    same = (tmp_path / "read-token").read_text(encoding="utf-8").strip() == read
    assert same and "restart the server" not in again

    assert main(["token", "--read-only", "--rotate", "--home", str(tmp_path)]) == 0
    capsys.readouterr()
    rotated = (tmp_path / "read-token").read_text(encoding="utf-8").strip() != read
    assert rotated and (tmp_path / "token").read_bytes() == full

    before = (tmp_path / "read-token").read_bytes()
    assert main(["token", "--rotate", "--home", str(tmp_path)]) == 0
    capsys.readouterr()
    assert (tmp_path / "token").read_bytes() != full
    assert (tmp_path / "read-token").read_bytes() == before


def test_read_only_token_never_prints_the_full_token_copied_into_its_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["token", "--home", str(tmp_path)]) == 0
    capsys.readouterr()
    full = (tmp_path / "token").read_text(encoding="utf-8").strip()
    (tmp_path / "read-token").write_text(full + "\n", encoding="utf-8")

    assert main(["token", "--read-only", "--home", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    hidden = full not in captured.out and full not in captured.err
    assert hidden and "holds the full token" in captured.err
    assert "relaybay token --read-only --rotate" in captured.err

    assert main(["token", "--read-only", "--rotate", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    read = (tmp_path / "read-token").read_text(encoding="utf-8").strip()
    own = read != full and full not in out and out.splitlines()[0] == read
    assert own and (tmp_path / "token").read_text(encoding="utf-8").strip() == full


def test_read_only_token_never_prints_an_old_full_token_the_server_still_accepts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["token", "--home", str(tmp_path)]) == 0
    capsys.readouterr()
    old = (tmp_path / "token").read_text(encoding="utf-8").strip()
    (tmp_path / "read-token").write_text(old + "\n", encoding="utf-8")
    assert main(["token", "--rotate", "--home", str(tmp_path)]) == 0
    capsys.readouterr()
    # The full token was rotated without a restart: the running server still accepts the old one.
    monkeypatch.setattr(cli, "running_health", lambda settings: {"token_id": token_id(old)})

    assert main(["token", "--read-only", "--home", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    hidden = old not in captured.out and old not in captured.err
    assert hidden and "full token" in captured.err


def test_read_only_token_warns_when_the_server_has_not_loaded_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main(["token", "--read-only", "--home", str(tmp_path)])
    capsys.readouterr()
    read = (tmp_path / "read-token").read_text(encoding="utf-8").strip()
    monkeypatch.setattr(cli, "running_health", lambda settings: {"read_token_id": token_id(read)})
    assert main(["token", "--read-only", "--home", str(tmp_path)]) == 0
    assert "WARNING" not in capsys.readouterr().err
    monkeypatch.setattr(cli, "running_health", lambda settings: {"read_token_id": None})
    assert main(["token", "--read-only", "--home", str(tmp_path)]) == 0
    assert "has not loaded this read-only token" in capsys.readouterr().err
