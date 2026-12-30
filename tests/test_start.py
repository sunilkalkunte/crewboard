"""Starts the real program, in a pseudo-terminal where a terminal is needed."""

import contextlib
import os
import pty
import re
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest

ROOT = Path(__file__).parent.parent


class Running:
    def __init__(self, env: dict[str, str], *args: str) -> None:
        self.terminal, output = pty.openpty()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "app", *args],
            cwd=ROOT, env=env, stdout=output, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        os.close(output)
        self.printed = ""

    def read(self) -> str:
        """What was printed, up to the access token or the end."""
        while "Access token: " not in self.printed or not self.printed.endswith("\n"):
            try:
                data = os.read(self.terminal, 4096)
            except OSError:
                break
            if not data:
                break
            self.printed += data.decode()
        return self.printed

    def token(self) -> str:
        found = re.search(r"Access token: (\S+)", self.read())
        assert found, self.process.communicate()[1]
        return found[1]

    def stop(self) -> str:
        self.process.terminate()
        with contextlib.suppress(OSError):  # how Linux reports the end
            while data := os.read(self.terminal, 4096):
                self.printed += data.decode()
        errors = self.process.communicate(timeout=10)[1]
        os.close(self.terminal)
        return errors


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = Dana <Okafor>\n")
    data = str(tmp_path / "crewboard-data")
    return os.environ | {"GIT_CONFIG_GLOBAL": str(config), "CREWBOARD_DATA_DIR": data}


@pytest.fixture
def start(env: dict[str, str]) -> Iterator[Callable[..., Running]]:
    started: list[Running] = []

    def run(*args: str, **extra: str) -> Running:
        started.append(Running(env | extra, *args))
        return started[-1]

    yield run
    for running in started:
        if running.process.returncode is None:
            running.stop()


@pytest.fixture
def port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as free:
        return int(free.getsockname()[1])


def sign_in(port: int, token: str) -> httpx2.Client:
    client = httpx2.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False)
    page = client.get("/sign-in").text
    found = re.search(r'name="csrf" value="([^"]+)"', page)
    assert found
    client.post("/sign-in", data={"csrf": found[1], "token": token})
    return client


def refused(running: Running) -> str:
    """The message of a start that must fail without printing a token."""
    errors = running.process.communicate(timeout=10)[1]
    assert running.process.returncode not in (0, None)
    assert "token:" not in (running.read() + errors).lower()
    assert "Traceback" not in errors
    return errors


def test_sign_in_and_restart(start: Callable[..., Running], port: int) -> None:
    first = start("--port", str(port))
    token = first.token()
    with contextlib.closing(sign_in(port, token)) as client:
        assert "Dana &lt;Okafor&gt;" in client.get("/").text
        client.get("/sign-in", params={"token": token})
        assert token not in first.stop()
        assert first.printed.count(token) == 1
        assert f"Access token: {token}" in first.printed.splitlines()

        second = start("--port", str(port))
        assert second.token() != token
        assert "Session ended" in client.get("/", follow_redirects=True).text


def test_listens_on_this_machine_only(start: Callable[..., Running], port: int) -> None:
    names = ("HOST", "UVICORN_HOST", "ADDRESS", "BIND")
    start("--port", str(port), **{name: "0.0.0.0" for name in names}).token()
    with socket.socket() as other:
        assert other.connect_ex(("127.0.0.1", port)) == 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
        except OSError:
            pytest.skip("this machine has no other address")
        address = probe.getsockname()[0]
    with socket.socket() as other:
        other.settimeout(2)
        assert other.connect_ex((address, port)) != 0


def test_ctrl_c_stops_quietly(start: Callable[..., Running], port: int) -> None:
    running = start("--port", str(port))
    running.token()
    for _ in range(100):
        try:
            httpx2.get(f"http://127.0.0.1:{port}/sign-in", trust_env=False)
            break
        except httpx2.TransportError:
            time.sleep(0.05)
    running.process.send_signal(2)
    assert "Traceback" not in running.process.communicate(timeout=10)[1]


def test_default_port(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import __main__

    asked: list[tuple[str, int]] = []

    def busy(address: tuple[str, int]) -> socket.socket:
        asked.append(address)
        raise OSError(48, "Address already in use")

    monkeypatch.setattr(sys, "argv", ["app"])
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(__main__, "read_person", lambda: "Dana")
    monkeypatch.setattr(socket, "create_server", busy)
    with pytest.raises(SystemExit):
        __main__.main()
    assert asked == [("127.0.0.1", 8765)]


@pytest.mark.parametrize("option", ["--host", "--address", "--bind"])
def test_no_option_for_the_address(start: Callable[..., Running], option: str) -> None:
    assert "unrecognized arguments" in refused(start(option, "0.0.0.0"))


def test_output_must_be_a_terminal(env: dict[str, str], port: int) -> None:
    command = [sys.executable, "-m", "app", "--port", str(port)]
    result = subprocess.run(
        command, check=False, cwd=ROOT, env=env, capture_output=True, text=True, timeout=10
    )
    assert result.returncode != 0
    assert result.stdout == ""
    assert "only starts when its output is a terminal" in result.stderr


def test_output_must_not_be_closed(env: dict[str, str], port: int) -> None:
    command = ["sh", "-c", 'exec "$0" -m app --port "$1" >&-', sys.executable, str(port)]
    result = subprocess.run(
        command, check=False, cwd=ROOT, env=env, capture_output=True, text=True, timeout=10
    )
    assert result.returncode != 0
    assert "only starts when its output is a terminal" in result.stderr


@pytest.mark.parametrize("config", ["", "[user]\n\tname =\n", '[user]\n\tname = "  "\n'])
def test_a_name_is_needed(
    start: Callable[..., Running], port: int, tmp_path: Path, config: str
) -> None:
    (tmp_path / "gitconfig").write_text(config)
    assert "git config --global user.name" in refused(start("--port", str(port)))


def test_an_error_from_git_is_shown(
    start: Callable[..., Running], port: int, tmp_path: Path
) -> None:
    config = tmp_path / "gitconfig"
    config.write_text("[user\n")
    errors = refused(start("--port", str(port)))
    assert str(config) in errors
    assert "git has none" not in errors


def test_git_is_needed(start: Callable[..., Running], port: int, tmp_path: Path) -> None:
    assert "Install git" in refused(start("--port", str(port), PATH=str(tmp_path)))


def test_a_busy_port(start: Callable[..., Running]) -> None:
    with socket.create_server(("127.0.0.1", 0)) as busy:
        port = busy.getsockname()[1]
        assert f"cannot use port {port}" in refused(start("--port", str(port)))


@pytest.mark.parametrize("port", ["0", "-1", "65536", "http", "", "80.5", "9" * 5000, "0000199999"])
def test_not_a_port(start: Callable[..., Running], port: str) -> None:
    assert "is not a port number" in refused(start(f"--port={port}"))


@pytest.mark.parametrize("port", ["80", "00080"])
def test_port_80_is_refused(start: Callable[..., Running], port: str) -> None:
    assert "port 80 does not work" in refused(start("--port", port))


# F03: AC-14, AC-15


def test_repos_survive_a_restart(
    start: Callable[..., Running], port: int, tmp_path: Path
) -> None:
    repo = tmp_path / "ledger-web"
    (repo / ".git").mkdir(parents=True)
    first = start("--port", str(port))
    with contextlib.closing(sign_in(port, first.token())) as client:
        found = re.search(r'name="csrf" value="([^"]+)"', client.get("/projects/add").text)
        assert found
        client.post("/projects/add", data={"csrf": found[1], "path": str(repo)})
        assert str(repo) not in first.stop() + first.printed
    second = start("--port", str(port))
    with contextlib.closing(sign_in(port, second.token())) as client:
        assert str(repo) in client.get("/projects").text


def test_without_a_data_folder_the_default_is_in_the_home_folder(
    start: Callable[..., Running], port: int, tmp_path: Path
) -> None:
    start("--port", str(port), CREWBOARD_DATA_DIR="", HOME=str(tmp_path)).token()
    assert (tmp_path / ".crewboard/crewboard.db").is_file()


@pytest.mark.parametrize("folder", ["data", "./data", "~/data", " "])
def test_a_relative_data_folder(start: Callable[..., Running], port: int, folder: str) -> None:
    errors = refused(start("--port", str(port), CREWBOARD_DATA_DIR=folder))
    assert "CREWBOARD_DATA_DIR" in errors and "full path" in errors
    assert not (ROOT / folder).exists()


@pytest.mark.parametrize("broken", ["file", "below a file", "locked", "text", "folder"])
def test_a_data_folder_that_cannot_be_used(
    start: Callable[..., Running], port: int, tmp_path: Path, broken: str
) -> None:
    data = tmp_path / "broken"
    if broken in ("file", "below a file"):
        data.write_text("")
        data = data / "data" if broken == "below a file" else data
    else:
        data.mkdir()
    if broken == "locked":
        data.chmod(0o500)
    elif broken == "text":
        (data / "crewboard.db").write_text("This is not a database. " * 50)
    elif broken == "folder":
        (data / "crewboard.db").mkdir()
    errors = refused(start("--port", str(port), CREWBOARD_DATA_DIR=str(data)))
    assert "cannot use its database" in errors and str(data) in errors


def test_a_newer_database_is_refused_and_not_changed(
    start: Callable[..., Running], port: int, tmp_path: Path
) -> None:
    file = tmp_path / "crewboard-data/crewboard.db"
    file.parent.mkdir()
    with contextlib.closing(sqlite3.connect(file)) as db:
        db.execute("PRAGMA user_version = 2")
    file.chmod(0o644)
    before = (file.read_bytes(), file.stat().st_mode, file.stat().st_mtime_ns)
    assert "newer version of Crewboard" in refused(start("--port", str(port)))
    assert (file.read_bytes(), file.stat().st_mode, file.stat().st_mtime_ns) == before
    assert list(file.parent.iterdir()) == [file]
