"""The stream, the watching of files and what pages need for live updates. Numbers: F07 spec.

What happens only in the browser was checked in a browser.
"""

import asyncio
import contextlib
import json
import os
import re
import shutil
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import live
from app.live import Live
from app.reader import Problem, watch
from app.store import Store, data_folder
from app.web import SCREENS
from tests.test_access import COOKIE, csrf, new_client, shown, sign_in
from tests.test_board import SPEC, save
from tests.test_repos import add, make_repo, remove
from tests.test_setup import EVENTS, STATUS, not_root, write
from tests.test_start import Running, env, port, start  # noqa: F401
from tests.test_start import sign_in as sign_in_to

ROOT = Path(__file__).parent.parent
SCRIPT = (ROOT / "app/static/live.js").read_text()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "ledger-web")


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "PAUSE", 0.01)
    monkeypatch.setattr(live, "BEAT", 0.05)


# AC-1: what counts as a change


def replaced(repo: Path) -> None:
    new = write(repo, "new.json", (repo / STATUS).read_text())
    new.rename(repo / STATUS)


CHANGES: dict[str, Callable[[Path], Any]] = {
    "status edited": lambda repo: save(repo, state="merged"),
    "same size": lambda repo: (repo / STATUS).write_text((repo / STATUS).read_text()[::-1]),
    "status replaced": replaced,
    "status removed": lambda repo: (repo / STATUS).unlink(),
    "spec edited": lambda repo: write(repo, SPEC, "# Other"),
    "spec removed": lambda repo: (repo / SPEC).unlink(),
    "spec created": lambda repo: write(repo, ".factory/002-b/spec.md", "# B"),
    "task added": lambda repo: (repo / ".factory/003-c").mkdir(),
    "task removed": lambda repo: shutil.rmtree(repo / ".factory/001-a"),
    "task renamed": lambda repo: (repo / ".factory/001-a").rename(repo / ".factory/009-z"),
    "factory gone": lambda repo: (repo / ".factory").rename(repo / "away"),
    "repo gone": lambda repo: repo.rename(repo.with_name("away")),
    "task closed": lambda repo: (repo / ".factory/001-a").chmod(0o400),
}


@pytest.mark.parametrize("name", CHANGES)
def test_changes_are_noticed(repo: Path, name: str) -> None:
    save(repo, spec="# Title")
    (repo / ".factory/002-b").mkdir()
    before = watch(str(repo))
    assert watch(str(repo)) == before
    CHANGES[name](repo)
    try:
        after = watch(str(repo))
    finally:
        if name == "task closed":
            (repo / ".factory/001-a").chmod(0o700)
    assert after != before


def test_a_folder_that_comes_back(repo: Path) -> None:
    save(repo)
    before = watch(str(repo))
    away = repo.with_name("away")
    repo.rename(away)
    assert watch(str(repo)) == Problem(".", "gone")
    away.rename(repo)
    assert watch(str(repo)) == before
    (repo / ".factory").rename(away)
    assert watch(str(repo)) == "missing"
    away.rename(repo / ".factory")
    assert watch(str(repo)) == before


def test_other_files_are_not_changes(repo: Path) -> None:
    save(repo)
    before = watch(str(repo))
    write(repo, EVENTS, "x")
    write(repo, ".factory/001-a/round-1/checks.json", "{}")
    write(repo, ".factory/001-a/worktree/status.json", "{}")
    write(repo, ".factory/Upper/status.json", "{}")
    write(repo, "factory.config.json", "{}")
    assert watch(str(repo)) == before


# AC-9


def test_no_file_is_opened(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, spec="# Title")
    write(repo, EVENTS, "x")
    write(repo, ".factory/001-a/worktree/.factory/002-b/status.json", "{}")
    write(repo, ".factory/Upper/status.json", "{}")
    folders: dict[int, str] = {}
    opened: list[str] = []
    real = os.open

    def record(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        opened.append(folders[fd])
        assert flags & os.O_DIRECTORY
        assert flags & os.O_NOFOLLOW or path == "."
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        return fd

    monkeypatch.setattr(os, "open", record)
    watch(str(repo))
    monkeypatch.setattr(os, "open", real)
    inside = {path for path in opened if path.startswith(f"{repo}/")}
    assert inside == {f"{repo}/.factory", f"{repo}/.factory/001-a"}


def test_links_and_fifos(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    save(outside, spec="# Title")
    factory = repo / ".factory"
    for name in ("001-a", "002-b"):
        (factory / name).mkdir(parents=True)
    (factory / "001-a/status.json").symlink_to(outside / STATUS)
    (factory / "001-a/spec.md").symlink_to("/dev/zero")
    os.mkfifo(factory / "002-b/status.json")
    os.mkfifo(factory / "002-b/spec.md")
    os.mkfifo(factory / "003-c")
    (factory / "004-d").symlink_to(outside / ".factory/001-a")
    before = watch(str(repo))
    assert isinstance(before, dict)
    assert list(before) == ["001-a", "002-b", "003-c", "004-d"]
    assert len(before["003-c"]) == len(before["004-d"]) == 1
    save(outside, state="merged", spec="# Other")
    assert watch(str(repo)) == before
    linked = tmp_path / "linked"
    linked.symlink_to(repo)
    assert watch(str(linked)) == Problem(".", "gone")
    factory.rename(tmp_path / "real")
    factory.symlink_to(tmp_path / "real")
    assert watch(str(repo)) == Problem(".factory", "link")


@not_root
def test_folders_without_permission(repo: Path) -> None:
    save(repo)
    found = []
    for folder, mode in ((repo / ".factory", 0o100), (repo / ".factory/001-a", 0)):
        folder.chmod(mode)
        try:
            found.append(watch(str(repo)))
        finally:
            folder.chmod(0o700)
    assert found[0] == Problem(".factory", "unreadable")
    assert isinstance(found[1], dict) and found[1] != watch(str(repo))


def test_watching_changes_nothing_and_closes_folders(repo: Path) -> None:
    save(repo, spec="# Title")
    (repo / ".factory/002-b").symlink_to(repo)

    def state() -> list[tuple[str, int, int]]:
        paths = [repo, *sorted(repo.rglob("*"))]
        return [(str(path), path.lstat().st_mtime_ns, path.lstat().st_ctime_ns) for path in paths]

    before, files = state(), len(os.listdir("/dev/fd"))
    for _ in range(5):
        watch(str(repo))
    assert state() == before
    assert len(os.listdir("/dev/fd")) == files


# AC-1, AC-2, AC-5: what the stream says


async def take(events: AsyncIterator[str], count: int) -> list[str]:
    return [(await anext(events)).removeprefix("data: ").strip() for _ in range(count)]


async def until(events: AsyncIterator[str], word: str) -> None:
    async with asyncio.timeout(5):
        while await take(events, 1) != [word]:
            pass


def new_store(repo: Path) -> Store:
    store = Store(data_folder())
    store.add(str(repo), "Dana")
    return store


def test_checks_are_reported(repo: Path, fast: None) -> None:
    save(repo)
    store = new_store(repo)

    async def run() -> None:
        events = Live(store).events(lambda: True)
        assert await take(events, 3) == ["changed", "same", "same"]
        save(repo, state="merged")
        await until(events, "changed")
        repo.rename(repo.with_name("away"))
        await until(events, "changed")
        assert await take(events, 2) == ["same", "same"]  # it cannot be read
        store.add(str(make_repo(repo.with_name("other"))), "Dana")
        await until(events, "changed")
        store.remove(store.repos()[0], "Dana")
        await until(events, "changed")

    asyncio.run(run())


def test_a_check_that_is_held_up(
    repo: Path, fast: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = new_store(repo)
    held = threading.Event()
    threads: list[int] = []

    def slow(path: str) -> object:
        threads.append(threading.get_ident())
        held.wait(10)
        return "missing"

    monkeypatch.setattr(live, "watch", slow)

    async def run() -> None:
        updates = Live(store)
        one, two = updates.events(lambda: True), updates.events(lambda: True)
        try:
            assert await take(one, 3) + await take(two, 3) == ["waiting"] * 6
            assert len(threads) == 1  # shared
        finally:
            held.set()
        await until(one, "changed")
        await until(two, "changed")
        assert threading.get_ident() not in threads

    asyncio.run(run())


def test_a_check_that_fails(repo: Path, fast: None, monkeypatch: pytest.MonkeyPatch) -> None:
    store = new_store(repo)

    def fail(path: str) -> object:
        raise RuntimeError("s3cret")

    async def run() -> None:
        events = Live(store).events(lambda: True)
        assert await take(events, 1) == ["changed"]
        monkeypatch.setattr(live, "watch", fail)
        await until(events, "waiting")
        assert await take(events, 2) == ["waiting", "waiting"]
        monkeypatch.setattr(live, "watch", watch)
        await until(events, "same")

    asyncio.run(run())


def test_the_stream_ends(repo: Path, fast: None, monkeypatch: pytest.MonkeyPatch) -> None:
    store = new_store(repo)

    async def run(answers: list[bool]) -> list[str]:
        return [event async for event in Live(store).events(lambda: answers.pop(0))]

    assert asyncio.run(run([False])) == []
    assert asyncio.run(run([True, False])) == []
    assert asyncio.run(run([True, True, False])) == ["data: changed\n\n"]


def test_the_timing() -> None:
    # The longest silence is a pause and then a wait. 5 seconds are allowed.
    assert live.PAUSE + live.BEAT <= 3


# AC-5


def test_the_stream_needs_a_session_and_the_right_host(client: TestClient) -> None:
    assert client.get("/live", headers={"Host": "evil.example"}).status_code == 400
    assert client.post("/live").status_code in (403, 405)
    client.cookies.clear()
    for cookie in (None, "unknown"):
        if cookie:
            client.cookies.set(COOKIE, cookie)
        response = client.get("/live")
        assert (response.status_code, response.text) == (303, "")
        assert response.headers["location"] == "/sign-in"


def post_sign_out(client: httpx2.Client) -> None:
    found = re.search(r'name="csrf" value="([^"]+)"', client.get("/").text)
    assert found
    client.post("/sign-out", data={"csrf": found[1]})


def test_an_open_stream_ends_with_its_session(
    start: Callable[..., Running],  # noqa: F811
    port: int,  # noqa: F811
) -> None:
    token = start("--port", str(port)).token()
    with (
        contextlib.closing(sign_in_to(port, token)) as client,
        client.stream("GET", "/live") as stream,
    ):
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert stream.headers["cache-control"] == "no-store"
        assert "connect-src 'self'" in stream.headers["content-security-policy"]
        lines = stream.iter_lines()
        assert next(lines) == "data: changed"
        post_sign_out(client)
        began = time.monotonic()
        rest = {line for line in lines if line}
        assert time.monotonic() - began < 5
        assert rest <= {"data: same"}


# AC-11


def test_ctrl_c_with_open_streams(
    start: Callable[..., Running],  # noqa: F811
    port: int,  # noqa: F811
) -> None:
    running = start("--port", str(port))
    with (
        contextlib.closing(sign_in_to(port, running.token())) as client,
        client.stream("GET", "/live") as one,
        client.stream("GET", "/live") as two,
    ):
        for stream in (one, two):
            assert next(stream.iter_lines()) == "data: changed"
        began = time.monotonic()
        running.process.send_signal(2)
        errors = running.process.communicate(timeout=10)[1]
        assert time.monotonic() - began < 5
        assert errors == ""


# AC-6


def test_a_tab_whose_session_was_ended_elsewhere(client: TestClient) -> None:
    assert client.get("/sign-in?ended").headers["location"] == "/"
    response = client.post("/sign-out", data={"csrf": csrf(client, "/")})
    assert shown(client.get(response.headers["location"]).text) == ["Signed out"]
    assert shown(client.get("/sign-in?ended").text) == ["Session ended"]
    assert shown(client.get("/sign-in").text) == []


def test_how_the_script_tells_an_ended_session(client: TestClient) -> None:
    assert client.get("/sign-in").status_code == 303
    client.cookies.clear()
    assert client.get("/sign-in").status_code == 200


# AC-2, AC-4, AC-6, AC-10: the pages


@pytest.mark.parametrize("path", [*SCREENS, "/projects/add"])
def test_signed_in_pages_are_live(client: TestClient, path: str) -> None:
    page = client.get(path).text
    header = page.split("<header>")[1].split("</header>")[0]
    assert '<span class="chip ok" id="live" hidden></span>' in header
    assert '<span class="mono" id="age" hidden></span>' in header
    assert '<p class="unseen" id="back" role="status"></p>' in page
    assert '<script src="/static/live.js" type="module"></script>' in page
    assert page.count('id="board"') == (path == "/")
    # HTMX keeps the path of a page in browser storage, so only pages that update in place load it.
    assert ("/static/htmx-2.0.11.min.js" in page) == (path in ("/", "/inbox"))


def test_htmx_runs_without_eval_styles_scripts_or_history(client: TestClient, repo: Path) -> None:
    add(client, repo)
    save(repo)
    for path in ("/", "/inbox", "/repos/1/tasks/001-a", "/repos/1/tasks/001-a/spec"):
        page = client.get(path).text
        assert '<script src="/static/htmx-2.0.11.min.js" defer></script>' in page
        config = re.search(r"<meta name=\"htmx-config\" content='([^']+)'>", page)
        assert config
        found = json.loads(config[1])
        for name in ("allowEval", "allowScriptTags", "includeIndicatorStyles", "historyEnabled"):
            assert found[name] is False


def test_sign_in_is_not_live(client: TestClient) -> None:
    client.cookies.clear()
    for path in ("/sign-in", "/sign-in?wrong", "/sign-in?ended"):
        page = client.get(path).text
        assert "live.js" not in page and "htmx" not in page
        assert 'id="live"' not in page and 'id="age"' not in page


def test_the_board_is_one_area_with_stable_ids(client: TestClient, repo: Path) -> None:
    def area() -> str:
        main = client.get("/").text.split('<main id="main" tabindex="-1">')[1].split("</main>")[0]
        assert main.strip().startswith('<div id="board">') and main.count("<h1>") == 1
        return main

    assert "Add your first repository" in area()
    add(client, repo)
    assert "Nothing needs you." in area()
    save(repo)
    write(repo, ".factory/002-b/status.json", "")
    for state in ("reviewing", "merged"):
        save(repo, state=state)
        assert 'id="task-1-001-a"' in area()
        assert "Could not be read" in area()
        assert re.search(r'<div class="columns" id="columns" role="region"[^>]* tabindex="0">', area())
        ids = re.findall(r'\sid="([^"]+)"', client.get("/").text)
        assert len(ids) == len(set(ids))
    remove(client, 1)
    assert "Add your first repository" in area()


def test_the_script_names_no_other_host_and_no_storage() -> None:
    assert not re.search(r"https?://|localStorage|sessionStorage|innerHTML\s*=|\beval\b", SCRIPT)


def test_the_buttons_that_are_turned_off(client: TestClient, repo: Path) -> None:
    add(client, repo)
    for path in ("/projects/add", "/projects/1/remove"):
        page = client.get(path).text
        forms = re.findall(r'<form class="card repo-form".*?</form>', page, re.DOTALL)
        assert len(forms) == 1
        # Without autocomplete="off", Firefox keeps a button disabled after a reload.
        assert len(re.findall(r'<button [^>]*autocomplete="off">', forms[0])) == 1
