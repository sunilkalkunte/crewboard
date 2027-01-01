"""The Board, its cards and the Task detail page. The numbers are those of the F06 spec."""

import json
import os
import re
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app import reader, views
from app.reader import Problem, Reason, Status, Task
from app.views import WHY, age
from tests.test_access import csrf, new_client, sign_in
from tests.test_reader import RECORD, VALID
from tests.test_repos import PANEL, add, make_repo, remove, text
from tests.test_setup import EVENTS, MIB, STATUS, not_root, write
from tests.test_shell import OURS, Outline

SPEC = ".factory/001-a/spec.md"
COLUMNS = ["Open", "In progress", "Waiting on you", "Done"]
EMPTY = "Nothing needs you."
UNREAD = "Could not be read"
DONE = (
    "Holds merges swfactory has recorded. "
    "A merge made by hand stays in Waiting on you until swfactory records it."
)
STATES = [
    ("approved", "Open", "Approved, not started", "idle"),
    ("building", "In progress", "Building", "work"),
    ("checking", "In progress", "Checking", "work"),
    ("checks_failed", "In progress", "Checks failed", "bad"),
    ("reviewing", "In progress", "In review", "work"),
    ("waiting_for_ci", "In progress", "Waiting for CI", "work"),
    ("awaiting_approval", "Waiting on you", "Approve spec", "need"),
    ("would_merge", "Waiting on you", "Ready to merge", "ok"),
    ("needs_human", "Waiting on you", "Needs human", "bad"),
    ("merged", "Done", "Merged", "ok"),
]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "code/ledger-web")


def registered(client: TestClient, folder: Path) -> Path:
    repo = make_repo(folder)
    assert add(client, repo).status_code == 303
    return repo


def save(repo: Path, name: str = "001-a", spec: str | bytes | None = None, **changes: Any) -> None:
    record = {**RECORD, "id": name, **changes}
    write(repo, f".factory/{name}/status.json", json.dumps(record))
    if spec is not None:
        write(repo, f".factory/{name}/spec.md", spec)


def ago(**time: float) -> str:
    return (datetime.now(UTC) - timedelta(**time)).isoformat()


def board(client: TestClient) -> str:
    response = client.get("/")
    assert response.status_code == 200
    return response.text.split("</header>")[1]


def columns(page: str) -> dict[str, list[str]]:
    """The cards in each column, after checking its count."""
    found = {}
    for name, part in re.findall(r'<section aria-label="([^"]+)">(.*?)</section>', page, re.DOTALL):
        found[name] = re.findall(r'<a class="card task".*?</a>', part, re.DOTALL)
        assert f'<h2 class="col-head">{name} · {len(found[name])}</h2>' in part
    assert list(found) == COLUMNS
    return found


def cards(client: TestClient) -> list[str]:
    return [card for column in columns(board(client)).values() for card in column]


def ids(cards: list[str]) -> list[str]:
    return [match[1] for card in cards if (match := re.search(r'href="[^"]*/([^"/]+)"', card))]


def unread(client: TestClient) -> list[str]:
    page = board(client)
    found = re.search(r'<section class="card unread".*?</section>', page, re.DOTALL)
    assert (UNREAD in page) == bool(found)
    if not found:
        return []
    assert page.index(found[0]) < page.index('class="columns"')
    assert not re.search(r"<(a|button)\b", found[0])
    return [
        text(f"</header>{item}") for item in re.findall(r"<li>.*?</li>", found[0], re.DOTALL)
    ]


# AC-1, AC-3


def test_states_and_columns(client: TestClient, repo: Path) -> None:
    for number, (state, *_) in enumerate(STATES):
        save(repo, f"{number:03}-x", state=state, updated=ago(hours=number + 1))
    page = board(client)
    assert "<h1>3 things need you.</h1>" in page and "not built" not in page
    found = columns(page)
    for name in COLUMNS:
        rows = [(n, row) for n, row in enumerate(STATES) if row[1] == name]
        assert ids(found[name]) == [f"{n:03}-x" for n, _ in rows]
        for card, (_, (_, _, label, kind)) in zip(found[name], rows, strict=True):
            assert f'<span class="chip {kind}">{label}</span>' in card


def test_every_state_has_a_column() -> None:
    states = [row[0] for row in STATES]
    assert set(views.STATES) == set(states)
    assert all(reader.STATUS["state"](state) for state in states)


def test_order(client: TestClient, tmp_path: Path) -> None:
    one, two = (registered(client, tmp_path / parent / "same") for parent in ("one", "two"))
    first = registered(client, tmp_path / "zzz/alpha")
    tie = "2026-01-01T00:00:00Z"
    for folder in (two, one, first):
        save(folder, "002-b", updated=tie)
        save(folder, "001-a", updated=tie)
        save(folder, "003-c", updated="unknown")
    save(two, "004-d", updated="2026-01-01T01:00:00.5+01:00")  # half a second later
    save(two, "005-e", updated=ago(minutes=-5))
    links = re.findall(r'href="/repos/(\d+/tasks/[^"]+)"', board(client))
    assert links == [
        "2/tasks/004-d",
        *(f"{n}/tasks/{name}" for n in (3, 1, 2) for name in ("001-a", "002-b")),
        "3/tasks/003-c", "1/tasks/003-c", "2/tasks/003-c", "2/tasks/005-e",
    ]  # fmt: skip


# AC-2


def test_a_card(client: TestClient, repo: Path) -> None:
    save(repo, spec="# Add export", updated=ago(minutes=72))
    [card] = cards(client)
    shown = text(f"</header>{card}")
    assert shown == "In review 1h 12m Add export 001-a · ledger-web round 2 of 3 low risk"


NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("since", "shown"),
    [
        ({"seconds": 0}, "<1m"),
        ({"seconds": 59.9}, "<1m"),
        ({"minutes": 1}, "1m"),
        ({"minutes": 35, "seconds": 59}, "35m"),
        ({"minutes": 59, "seconds": 59}, "59m"),
        ({"hours": 1}, "1h"),
        ({"minutes": 72}, "1h 12m"),
        ({"hours": 2, "seconds": 59}, "2h"),
        ({"hours": 23, "minutes": 59}, "23h 59m"),
        ({"days": 1}, "1d"),
        ({"days": 3, "hours": 23}, "3d"),
        ({"days": 400}, "400d"),
    ],
)
def test_ages(since: dict[str, float], shown: str) -> None:
    updated = NOW - timedelta(**since)
    east = updated.astimezone(timezone(timedelta(hours=5, minutes=30)))
    for value in (updated.isoformat(), updated.isoformat().replace("+00:00", "Z"), east.isoformat()):
        found = age(value, NOW)
        assert found == timedelta(**since)
        assert views.shown_age(found) == shown


@pytest.mark.parametrize(
    "updated",
    [
        "", "s3cret", "2026-01-01", "2026-01-01T00:00:00", "2026-01-01 00:00:00Z",
        "2026-01-01x00:00:00Z", "2026-13-01T00:00:00Z", "1767225600", "2026-03-01T12:00:01Z",
        "2026-03-01T12:00:00-00:01", "9999-12-31T23:59:59-23:59", "\0", "T", "9" * 5000,
    ],
)  # fmt: skip
def test_unknown_ages(updated: str) -> None:
    assert age(updated, NOW) is None
    assert views.shown_age(None) == "age unknown"


def test_the_oldest_age() -> None:
    assert age("0001-01-01T00:00:00+23:59", NOW) is not None


def test_a_task_updated_while_the_board_is_read_has_an_age(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = reader.board

    def slow(path: str) -> dict[str, Task] | Problem:
        save(repo, updated=ago())
        return real(path)

    monkeypatch.setattr(reader, "board", slow)
    [card] = cards(client)
    assert "&lt;1m" in card


@pytest.mark.parametrize(
    ("number", "shown"),
    [
        (0, "no round checked yet"),
        (1, "round 1 of 3"),
        (3, "round 3 of 3"),
        (4, "round 4"),
        (10**4000, f"round {10**4000}"),
    ],
)
def test_rounds(client: TestClient, repo: Path, number: int, shown: str) -> None:
    save(repo, round=number)
    [card] = cards(client)
    assert f"<span>{shown}</span>" in card


@pytest.mark.parametrize(
    ("risk", "bars", "shown"),
    [("low", "b1", "low risk"), ("high", "b3", "high risk"), (None, None, "risk not recorded")],
)
def test_risk(
    client: TestClient, repo: Path, risk: str | None, bars: str | None, shown: str
) -> None:
    save(repo, risk=risk)
    [card] = cards(client)
    assert text(f"</header>{card}").endswith(shown)
    assert re.findall(r'class="bars (\w+)" aria-hidden="true"', card) == ([bars] if bars else [])
    assert card.count("<i></i>") == (3 if bars else 0)


# AC-4


def test_the_empty_state(client: TestClient, repo: Path) -> None:
    for name in (".factory", ".factory/002-b"):
        page = board(client)
        assert [len(found) for found in columns(page).values()] == [0, 0, 0, 0]
        assert f"<h1>{EMPTY}</h1>" in page and page.count(EMPTY) == 1
        assert PANEL not in page and UNREAD not in page
        assert not re.search(r"<(a|button)\b", page)
        (repo / name).mkdir()
    save(repo, state="merged")
    assert f"<h1>{EMPTY}</h1>" in board(client)
    write(repo, STATUS, "")
    assert EMPTY not in board(client) and len(unread(client)) == 1
    remove(client, 1)
    page = board(client)
    assert PANEL in page and EMPTY not in page and "columns" not in page


# AC-5


def test_reasons() -> None:
    assert set(WHY) == set(get_args(Reason))
    assert len(set(WHY.values())) == len(WHY)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("", "empty"),
        ('{"s3cret": s3cret', "invalid"),
        (" " * (MIB + 1), "too_large"),
        ('{"version": 7654321}', "unsupported_version"),
    ],
)
def test_unusable_status_files(
    client: TestClient, repo: Path, content: str, reason: Reason
) -> None:
    write(repo, STATUS, content)
    write(repo, SPEC, "# s3cret")
    save(repo, "002-b")
    assert unread(client) == [f"ledger-web · 001-a {STATUS} {WHY[reason]}"]
    page = board(client)
    assert ids(cards(client)) == ["002-b"]
    for hidden in ("s3cret", "7654321", "Expecting", "Errno"):
        assert hidden not in page


def test_unexpected_content_names_the_field(client: TestClient, repo: Path) -> None:
    save(repo, state="s3cret")
    assert unread(client) == [f"ledger-web · 001-a {STATUS} {WHY['unexpected']} Field: state"]
    assert "s3cret" not in board(client)


def test_status_files_and_folders_of_another_kind(
    client: TestClient, repo: Path, tmp_path: Path
) -> None:
    save(tmp_path / "real")
    (repo / STATUS).mkdir(parents=True)
    (repo / ".factory/002-b").symlink_to(tmp_path / "real/.factory/001-a")
    write(repo, ".factory/003-c/x", "").with_name("status.json").symlink_to(tmp_path / "real")
    assert unread(client) == [
        f"ledger-web · 001-a {STATUS} {WHY['not_file']}",
        f"ledger-web · 002-b .factory/002-b {WHY['link']}",
        f"ledger-web · 003-c .factory/003-c/status.json {WHY['link']}",
    ]
    assert cards(client) == []


@not_root
def test_a_task_folder_that_cannot_be_searched(client: TestClient, repo: Path) -> None:
    save(repo)
    (repo / ".factory/001-a").chmod(0)
    try:
        found = unread(client)
    finally:
        (repo / ".factory/001-a").chmod(0o700)
    assert found == [f"ledger-web · 001-a .factory/001-a {WHY['unreadable']}"]


@pytest.mark.parametrize("kind", ["file", "folder", "fifo", "broken link", "none"])
def test_no_status_recorded(client: TestClient, repo: Path, kind: str) -> None:
    spec = repo / SPEC
    spec.parent.mkdir(parents=True)
    if kind == "file":
        spec.write_text("# s3cret")
    elif kind == "folder":
        spec.mkdir()
    elif kind == "fifo":
        os.mkfifo(spec)
    elif kind == "broken link":
        spec.symlink_to("nothing")
    page = board(client)
    if kind == "none":
        assert unread(client) == [] and "001-a" not in page and EMPTY in page
    else:
        assert unread(client) == [f"ledger-web · 001-a {STATUS} No status recorded"]
        assert cards(client) == [] and EMPTY not in page and "s3cret" not in page


def test_repos_that_cannot_be_read(client: TestClient, tmp_path: Path) -> None:
    names = ["file", "fine", "gone", "link", "linked", "none"]
    repos = {name: registered(client, tmp_path / "code" / name) for name in names}
    for name in ("fine", "gone", "linked"):
        save(repos[name])
    write(repos["file"], ".factory", "x")
    (repos["link"] / ".factory").symlink_to(repos["fine"] / ".factory")
    repos["gone"].rename(tmp_path / "gone")
    repos["linked"].rename(tmp_path / "linked")
    repos["linked"].symlink_to(tmp_path / "linked")
    assert unread(client) == [
        f"file .factory {WHY['not_folder']}",
        f"gone repository folder {WHY['gone']}",
        f"link .factory {WHY['link']}",
        f"linked repository folder {WHY['gone']}",
    ]
    [card] = cards(client)
    assert "001-a · fine" in card


@not_root
def test_a_factory_folder_that_cannot_be_listed(client: TestClient, repo: Path) -> None:
    save(repo)
    (repo / ".factory").chmod(0o100)
    try:
        found = unread(client)
    finally:
        (repo / ".factory").chmod(0o700)
    assert found == [f"ledger-web .factory {WHY['unreadable']}"]


# AC-6


def test_repo_text_is_escaped(client: TestClient, tmp_path: Path) -> None:
    name = "<img src=x>\"&'"
    repo = registered(client, tmp_path / name)
    title = "<script>alert(1)</script> **bold** [a](javascript:x) \"&'"
    save(repo, spec=f"# {title}")
    write(repo, ".factory/002-b/status.json", "")
    for page in (board(client), client.get("/repos/1/tasks/001-a").text):
        assert str(escape(title)) in page
        assert "<img" not in page and "<script>" not in page and "<strong>bold" not in page
        assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?! src=)|https?://", page)
    assert board(client).count(str(escape(name))) == 2


def test_long_text_wraps() -> None:
    for selector in (".task", ".unread li", ".task-title"):
        assert OURS[selector]["overflow-wrap"] == "anywhere"


# AC-7


def test_a_card_opens_its_task(client: TestClient, tmp_path: Path) -> None:
    for name in ("one", "two"):
        save(registered(client, tmp_path / name), spec=f"# Title {name}")
    links = [match[1] for card in cards(client) if (match := re.search(r'href="([^"]+)"', card))]
    assert links == ["/repos/1/tasks/001-a", "/repos/2/tasks/001-a"]
    for link, name in zip(links, ("one", "two"), strict=True):
        page = client.get(link).text
        assert "<title>Crewboard: 001-a</title>" in page
        assert f"001-a · {name} · branch factory/001-a · History Title {name} In review" in text(page)
        assert "not built" not in page
        assert re.findall(r"<h1[^>]*>(.*?)</h1>", page) == [f"Title {name}"]
        found = Outline(page).found
        assert [t for _, attrs, t in found if attrs.get("aria-current") == "page"] == ["Board"]
    client.cookies.clear()
    assert client.get(links[0]).headers["location"] == "/sign-in"


@pytest.mark.parametrize(
    "path",
    [
        "2/tasks/001-a", "01/tasks/001-a", "x/tasks/001-a", "1/tasks/002-b", "1/tasks/003-c",
        "1/tasks/004-d", "1/tasks/005-e", "1/tasks/001-A", "1/tasks/001-a%0A", "1/tasks/%2e%2e",
        "1/tasks/..%2f001-a", "1/tasks/%00", "1/tasks/" + "a" * 5000, "1/tasks/",
    ],
)  # fmt: skip
def test_tasks_that_cannot_be_opened(client: TestClient, repo: Path, path: str) -> None:
    save(repo)
    write(repo, ".factory/003-c/status.json", "s3cret")
    write(repo, ".factory/004-d/spec.md", "# s3cret")
    (repo / ".factory/005-e").symlink_to(repo / ".factory/001-a")
    response = client.get(f"/repos/{path}")
    assert (response.status_code, response.text.lower()) == (404, "not found")


def test_a_task_of_a_repo_that_is_gone(client: TestClient, repo: Path, tmp_path: Path) -> None:
    save(repo)
    assert client.get("/repos/1/tasks/001-a").status_code == 200
    repo.rename(tmp_path / "away")
    assert client.get("/repos/1/tasks/001-a").status_code == 404


# AC-8, AC-9


def test_the_done_note_and_no_actions(client: TestClient, repo: Path) -> None:
    for number, (state, *_) in enumerate(STATES):
        save(repo, f"{number:03}-x", state=state)
    page = board(client)
    assert DONE in page.split('aria-label="Done"')[1]
    assert page.count(DONE) == 1
    assert len(re.findall("<a ", page)) == len(STATES) + 3  # the rows of "Needs you now"
    for shown in (page, client.get("/repos/1/tasks/000-x").text.split("</header>")[1]):
        assert not re.search(r"<(button|form|input)\b|New task|Stop", shown)


# AC-10


@pytest.mark.parametrize(
    ("spec", "title"),
    [
        ("# Title", "Title"),
        ("#  Title \t\r\nx", "Title"),
        ("text\n## No\n#No\n # No\n# Title\n# Other", "Title"),
        ("---\nid: x\n# comment\n---\n\n# Title", "Title"),
        ("---\r\n# comment\r\n---\r\n# Title\r\n", "Title"),
        ("---\n---\n# Title", "Title"),
        ("\n---\n# Title\n---\n# Other", "Title"),
        ("x\u2028# No\x0b# No\r# No\n# Title", "Title"),
        ("---\n# comment\n", None),
        ("# \n# Other", None),
        ("#", None),
        ("", None),
        (b"# \xff", None),
        (b"# Title\n\xed\xa0\x80", None),
        ("# " + "é" * 200, "é" * 200),
        ("# " + "é" * 201, "é" * 200 + "…"),
        ("# Title".ljust(MIB), "Title"),
        ("# Title".ljust(MIB + 1), None),
    ],
)
def test_titles(client: TestClient, repo: Path, spec: str | bytes, title: str | None) -> None:
    save(repo, spec=spec)
    assert reader.board(str(repo)) == {"001-a": Task(VALID, title)}
    assert reader.titled_task(str(repo), "001-a") == Task(VALID, title)
    [card] = cards(client)
    assert f'<strong class="task-title">{title or "001-a"}</strong>' in card
    assert unread(client) == []


@pytest.mark.parametrize("kind", ["missing", "link", "folder", "fifo", "device", "closed"])
def test_specs_that_cannot_be_read(client: TestClient, repo: Path, kind: str) -> None:
    save(repo)
    spec = repo / SPEC
    if kind == "link":
        spec.symlink_to(write(repo, "real.md", "# s3cret"))
    elif kind == "folder":
        spec.mkdir()
    elif kind == "fifo":
        os.mkfifo(spec)
    elif kind == "device":
        spec.symlink_to("/dev/zero")
    elif kind == "closed":
        if not os.geteuid():
            pytest.skip("root may open everything")
        spec.write_text("# s3cret")
        spec.chmod(0)
    assert reader.board(str(repo)) == {"001-a": Task(VALID, None)}
    [card] = cards(client)
    assert '<strong class="task-title">001-a</strong>' in card
    assert unread(client) == []
    assert "<h1 class=\"task-title\">001-a</h1>" in client.get("/repos/1/tasks/001-a").text


# AC-11, AC-12


def test_what_is_opened(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, spec="# Title")
    save(repo, "002-b", spec="# Other")
    write(repo, ".factory/003-c/status.json", "{")
    write(repo, ".factory/003-c/spec.md", "# Unused")
    write(repo, ".factory/004-d/spec.md", "# Unused")
    write(repo, EVENTS, "broken")
    write(repo, "factory.config.json", "{}")
    for name in ("result.json", "approval.json", "round-1/diff.patch", "worktree/spec.md"):
        write(repo, f".factory/001-a/{name}", "x")
    folders: dict[int, str] = {}
    opened: set[str] = set()
    real = os.open

    def record_open(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        opened.add(folders[fd])
        assert flags & os.O_NOFOLLOW or path == "."
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        return fd

    def during(call: str, *args: str) -> set[str]:
        opened.clear()
        monkeypatch.setattr(os, "open", record_open)
        getattr(reader, call)(str(repo), *args)
        monkeypatch.setattr(os, "open", real)
        root = f"{repo}/.factory/"
        return {path.removeprefix(root) for path in opened if path.startswith(root)}

    one = {"001-a", "001-a/status.json", "001-a/spec.md"}
    assert during("titled_task", "001-a") == one
    assert during("board") == one | {
        "002-b", "002-b/status.json", "002-b/spec.md", "003-c", "003-c/status.json", "004-d",
    }  # fmt: skip
    assert "001-a/spec.md" not in during("records") | during("task", "001-a")


def test_the_event_log_has_no_effect(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object) -> None:
        raise AssertionError("the event log was read")

    monkeypatch.setattr(reader, "events", forbidden)
    save(repo)
    os.mkfifo(repo / EVENTS)
    assert ids(cards(client)) == ["001-a"] and unread(client) == []


def test_files_are_read_again(client: TestClient, repo: Path) -> None:
    for title in ("One", "Two"):
        save(repo, spec=f"# {title}")
        assert title in cards(client)[0]
        assert title in client.get("/repos/1/tasks/001-a").text


def test_files_are_closed(repo: Path) -> None:
    save(repo, spec="# Title")
    save(repo, "002-b", spec=b"\xff")
    write(repo, ".factory/003-c/spec.md", "")
    (repo / ".factory/004-d").symlink_to(repo)
    save(repo, "005-e")
    os.mkfifo(repo / ".factory/005-e/spec.md")
    before = len(os.listdir("/dev/fd"))
    for _ in range(5):
        reader.board(str(repo))
        for name in ("001-a", "002-b", "003-c", "004-d", "005-e", "006-f"):
            reader.titled_task(str(repo), name)
    assert len(os.listdir("/dev/fd")) == before


def test_the_reader_runs_off_the_event_loop(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(repo)
    threads: list[int] = []

    async def loop() -> None:
        threads.append(threading.get_ident())

    client.app.app.add_api_route("/loop", loop)  # type: ignore[attr-defined]
    client.get("/loop")
    real = reader.status

    def recorded(factory: int, name: str) -> Any:
        threads.append(threading.get_ident())
        return real(factory, name)

    monkeypatch.setattr(reader, "status", recorded)
    client.get("/")
    client.get("/repos/1/tasks/001-a")
    # Task detail reads the tasks as well, for the badge.
    assert len(threads) == 4 and threads[0] not in threads[1:]


def test_a_valid_status_is_a_record(repo: Path) -> None:
    save(repo)
    found = reader.titled_task(str(repo), "001-a")
    assert isinstance(found, Task) and isinstance(found.status, Status)
    assert reader.titled_task(str(repo), "../x") == Problem(None, "invalid_id")
    assert reader.titled_task(str(repo), "002-b") is None


# AC-13


def test_forms_still_work(client: TestClient, repo: Path) -> None:
    data = {"csrf": csrf(client, "/")}
    refused = client.post("/projects/1/remove", data=data, headers={"Origin": "null"})
    assert refused.status_code == 403
    assert refused.headers["referrer-policy"] == "same-origin"
    assert remove(client, 1).status_code == 303
