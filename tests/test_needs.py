"""The headline and "Needs you now" on the Board, the Inbox and its badge. Numbers: F12 spec.

What happens only in the browser was checked in a browser.
"""

import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app import reader, web
from app.web import SCREENS
from tests.test_access import csrf, new_client, sign_in
from tests.test_board import SPEC, ago, board, cards, registered, save
from tests.test_live import SCRIPT
from tests.test_repos import PANEL, text
from tests.test_setup import EVENTS, STATUS, write
from tests.test_shell import OURS, Outline

NOTE = "Some tasks could not be read and are not counted."
NOTHING = "Nothing needs you."
NOTHING_READ = "Nothing needs you in the tasks Crewboard could read."
CALM = "Nothing is escalated."
CALM_READ = "Nothing is escalated in the tasks Crewboard could read."
TASK = "/repos/1/tasks/001-a"
WAITING = ("awaiting_approval", "would_merge", "needs_human")


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "code/ledger-web")


def heading(page: str) -> str:
    [found] = re.findall(r"<h1>(.*?)</h1>", page)
    return found


def entries(page: str) -> list[str]:
    """The rows of "Needs you now", or the entries of the Inbox, after checking the count."""
    found = re.search(r'<section class="card (?:needs|inbox)".*?</section>', page, re.DOTALL)
    if not found:
        return []
    rows = re.split(r"\n    <li>\n", found[0])[1:]
    assert re.search(r"· (\d+)</h2>", found[0])[1] == str(len(rows))  # type: ignore[index]
    return rows


def plain(part: str) -> str:
    return text(f"</header>{part}")


def links(part: str) -> list[dict[str, str | None]]:
    return [attrs for tag, attrs, _ in Outline(part).found if tag == "a"]


def to_tasks(part: str) -> list[dict[str, str | None]]:
    """The links without "History": see test_audit.py."""
    return [attrs for attrs in links(part) if not (attrs["href"] or "").startswith("/audit?")]


def inbox(client: TestClient) -> str:
    response = client.get("/inbox")
    assert response.status_code == 200
    return response.text.split("</header>")[1]


def badge(client: TestClient, path: str) -> tuple[str | None, str]:
    """The accessible name of the Inbox link, and the number shown in it."""
    return in_header(client.get(path).text)


def in_header(page: str) -> tuple[str | None, str]:
    header = Outline(page.split("<header>")[1].split("</header>")[0]).found
    [name] = [attrs["aria-label"] for _, attrs, _ in header if attrs.get("id") == "to-inbox"]
    [(hidden, number)] = [
        ("hidden" in attrs, shown) for _, attrs, shown in header if attrs.get("id") == "inbox-count"
    ]
    assert hidden == (number == "")
    return name, number


# AC-1, AC-2, AC-3


def test_the_headline(client: TestClient, repo: Path) -> None:
    for number, state in enumerate(WAITING, 1):
        save(repo, f"00{number}-x", state=state)
        save(repo, f"10{number}-x", state="building")
        page = client.get("/").text
        expected = "1 thing needs you." if number == 1 else f"{number} things need you."
        assert heading(page) == expected and NOTE not in page
        assert "<title>Crewboard: Board</title>" in page
    write(repo, STATUS, "")
    page = board(client)
    assert heading(page) == "3 things need you." and page.count(NOTE) == 1
    assert page.index("</h1>") < page.index(NOTE) < page.index("Needs you now")
    assert "Could not be read" in page


def test_the_headline_with_nothing_waiting(
    client: TestClient, repo: Path, tmp_path: Path
) -> None:
    for state in (None, "building", "merged"):
        if state:
            save(repo, state=state)
        page = board(client)
        assert heading(page) == NOTHING and page.count(NOTHING) == 1
        assert NOTE not in page and entries(page) == [] and "Needs you now" not in page
    registered(client, tmp_path / "other").rename(tmp_path / "gone")
    page = board(client)
    assert heading(page) == NOTHING_READ and NOTE in page and NOTHING not in page


# AC-4, AC-5, AC-7


@pytest.mark.parametrize(
    ("state", "risk", "what", "link", "address"),
    [
        ("awaiting_approval", "high", "Approve the spec (high risk)", "Review spec", f"{TASK}/spec"),
        ("awaiting_approval", "low", "Approve the spec (low risk)", "Review spec", f"{TASK}/spec"),
        ("awaiting_approval", None, "Approve the spec", "Review spec", f"{TASK}/spec"),
        ("would_merge", "high", "Ready to merge", "Open task", TASK),
        ("needs_human", "high", "Needs human: check the task", "Open task", TASK),
    ],
)
def test_a_row(
    client: TestClient, repo: Path, state: str, risk: str | None, what: str, link: str, address: str
) -> None:
    for spec, title in ((None, "001-a"), ("# Add export", "Add export")):
        save(repo, state=state, risk=risk, spec=spec, reasons=["s3cret reason"])
        page = board(client)
        [row] = entries(page)
        assert plain(row) == f"{what} 001-a · ledger-web · {title} {link}"
        [attrs] = links(row)
        assert attrs["href"] == address
        assert client.get(address).status_code == 200
        assert "<button" not in page and "<form" not in page and "s3cret" not in page
        assert page.index("Needs you now") < page.index('class="columns"')
        assert len(cards(client)) == 1


def test_the_waiting_order(client: TestClient, tmp_path: Path) -> None:
    one, two = (registered(client, tmp_path / parent / "same") for parent in ("one", "two"))
    first = registered(client, tmp_path / "zzz/alpha")
    tie = "2026-01-01T00:00:00Z"
    for folder in (two, one, first):
        for name in ("002-b", "001-a"):
            save(folder, name, updated=tie, state="needs_human")
        save(folder, "003-c", updated="unknown", state="needs_human")
    save(two, "004-d", updated="2026-01-01T01:00:00.5+01:00", state="needs_human")
    save(two, "005-e", updated=ago(minutes=-5), state="needs_human")
    save(two, "006-f", updated="2025-12-31T23:59:59Z", state="needs_human")
    for page in (board(client), inbox(client)):
        assert [attrs["href"] for row in entries(page) for attrs in to_tasks(row)] == [
            f"/repos/{task}" for task in (
                "2/tasks/006-f",
                *(f"{n}/tasks/{name}" for n in (3, 1, 2) for name in ("001-a", "002-b")),
                "2/tasks/004-d",
                "3/tasks/003-c", "1/tasks/003-c", "2/tasks/003-c", "2/tasks/005-e",
            )
        ]  # fmt: skip


# AC-6, AC-10


def test_link_names_and_ids(client: TestClient, tmp_path: Path) -> None:
    repos = [registered(client, tmp_path / name) for name in ("one", "two")]
    seen = []
    for state in ("awaiting_approval", "needs_human"):
        for repo in repos:
            save(repo, state=state)
        for path in ("/", "/inbox"):
            page = client.get(path).text
            ids = re.findall(r'\sid="([^"]+)"', page)
            assert len(ids) == len(set(ids))
            every = [attrs for row in entries(page) for attrs in links(row)]
            assert all("001-a" in (attrs["aria-label"] or "") for attrs in every)
            found = [attrs for row in entries(page) for attrs in to_tasks(row)]
            seen.append([attrs["id"] for attrs in found])
    assert seen == [["need-1-001-a", "need-2-001-a"], [], *[["need-1-001-a", "need-2-001-a"]] * 2]


# AC-8, AC-15


def test_no_repos(client: TestClient) -> None:
    page = board(client)
    assert heading(page) == "Board" and PANEL in page
    page = inbox(client)
    assert heading(page) == "Inbox" and PANEL in page
    for absent in ("Also waiting", CALM, "Needs human", NOTE):
        assert absent not in page
    assert badge(client, "/") == ("Inbox", "")


# AC-9, AC-10, AC-11, AC-16


def test_the_inbox_lists_only_tasks_that_need_a_human(client: TestClient, repo: Path) -> None:
    for number, state in enumerate([*WAITING, "building", "merged"]):
        save(repo, f"00{number}-x", state=state)
    page = inbox(client)
    [entry] = entries(page)
    assert "Needs human · 1" in page and "002-x" in entry
    assert "not built" not in page and not re.search(r"<(button|form|input|textarea)\b", page)
    assert "Skip for now" not in page
    client.cookies.clear()
    assert client.get("/inbox").headers["location"] == "/sign-in"


def test_an_entry(client: TestClient, repo: Path) -> None:
    save(repo, state="needs_human", reasons=["B", "A", "B"], updated=ago(minutes=72))
    [entry] = entries(inbox(client))
    assert plain(entry) == "001-a 001-a · ledger-web · 1h 12m B A B History Open task"
    assert re.findall(r'<li class="text">(.*?)</li>', entry) == ["B", "A", "B"]
    assert to_tasks(entry)[0]["href"] == TASK
    save(repo, state="needs_human", reasons=[], updated="x", spec="# Add export")
    [entry] = entries(inbox(client))
    assert plain(entry) == (
        "Add export 001-a · ledger-web · age unknown No reason recorded History Open task"
    )


# AC-11, AC-24


def test_repo_text_is_escaped(client: TestClient, tmp_path: Path) -> None:
    name = "<img src=x>\"&'"
    repo = registered(client, tmp_path / name)
    nasty = "<script>alert(1)</script> [a](javascript:x) https://example.com \"&'"
    save(repo, state="needs_human", spec=f"# {nasty}", reasons=[nasty, "line\n  two"])
    for page, count in ((board(client), 2), (inbox(client), 2)):
        assert page.count(str(escape(nasty))) == count
        assert str(escape(name)) in page
        assert "<img" not in page and "<script" not in page
        for attrs in links(page):
            address = f"{attrs['href']} {attrs.get('id')}"
            assert re.fullmatch(r"[a-z0-9/ ?=-]+", address.replace("None", ""))
    assert "line\n  two</li>" in inbox(client)


# AC-12, AC-13, AC-14


@pytest.mark.parametrize(
    ("specs", "merges", "line"),
    [
        (0, 0, "no specs or merges"),
        (1, 0, "1 spec"),
        (0, 1, "1 merge"),
        (2, 1, "2 specs and 1 merge"),
        (1, 2, "1 spec and 2 merges"),
    ],
)
@pytest.mark.parametrize("escalated", [False, True])
@pytest.mark.parametrize("broken", [False, True])
def test_below_the_list(
    client: TestClient, repo: Path, specs: int, merges: int, line: str, escalated: bool, broken: bool
) -> None:
    for number in range(specs):
        save(repo, f"1{number}", state="awaiting_approval")
    for number in range(merges):
        save(repo, f"2{number}", state="would_merge")
    if escalated:
        save(repo, state="needs_human")
    if broken:
        write(repo, ".factory/3/status.json", "")
    page = inbox(client)
    if broken and not specs + merges:
        line += " in the tasks Crewboard could read"
    assert f"Also waiting: {line}.\n" in re.sub(r"<[^>]*>", "", page)
    assert (f">{CALM}<" in page) == (not escalated and not broken)
    assert (f">{CALM_READ}<" in page) == (not escalated and broken)
    assert (NOTE in page) == broken
    to_board = [attrs for attrs in links(page) if attrs["href"] == "/"]
    assert len(to_board) == broken + bool(specs) + bool(merges)
    assert all(attrs.get("id") for attrs in links(page))  # so that an update keeps the focus


# AC-17, AC-18


def test_the_badge_is_on_every_page(client: TestClient, repo: Path) -> None:
    write(repo, ".factory/009-z/status.json", "")
    paths = [*SCREENS, "/projects/add", "/projects/1/remove", TASK, f"{TASK}/spec"]
    save(repo, state="would_merge")
    save(repo, "002-b", state="awaiting_approval")
    for count, expected in enumerate([
        ("Inbox", ""),
        ("Inbox, 1 task needs a human", "1"),
        ("Inbox, 2 tasks need a human", "2"),
    ]):  # fmt: skip
        if count:
            save(repo, f"10{count}", state="needs_human")
        assert [badge(client, path) for path in paths] == [expected] * len(paths)
        data = {"csrf": csrf(client, "/"), "path": "x"}
        refused = client.post("/projects/add", data=data)
        assert refused.status_code == 422 and in_header(refused.text) == expected
        answer = client.get("/inbox/count")
        assert answer.json() == {"count": count, "label": expected[0]}
        assert answer.headers["cache-control"] == "no-store"


# AC-19, AC-20, AC-21, AC-22: how the pages and the script are written


def test_the_inbox_is_one_area_below_its_heading(client: TestClient, repo: Path) -> None:
    for state in ("building", "needs_human"):
        save(repo, state=state)
        main = client.get("/inbox").text.split('<main id="main" tabindex="-1">')[1]
        main = main.split("</main>")[0].strip()
        assert main.startswith('<h1>Inbox</h1>\n<div id="inbox">') and main.endswith("</div>")


def test_the_count_needs_a_session(client: TestClient) -> None:
    client.cookies.clear()
    response = client.get("/inbox/count")
    assert (response.status_code, response.text) == (303, "")
    assert response.headers["location"] == "/sign-in"


def test_the_count_does_not_check_the_setup(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(path: str) -> None:
        raise AssertionError("the setup was checked")

    monkeypatch.setattr(web, "check", forbidden)
    assert client.get("/inbox/count").status_code == 200


def test_the_script_changes_only_the_badge() -> None:
    count = SCRIPT.split("async function count() {")[1].split("\n}\n")[0]
    assert 'fetch("/inbox/count", options)' in count and 'redirect: "manual"' in count
    assert "badge.textContent" in count and "RETRY" in count.split("catch")[1]
    assert "area" not in count and "htmx" not in count and "replace" not in count


# AC-23


def test_what_is_read(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, state="needs_human", spec="# Title")
    write(repo, EVENTS, "x")
    write(repo, "factory.config.json", "{}")
    write(repo, ".factory/001-a/round-1/checks.json", "{}")
    folders: dict[int, str] = {}
    opened: set[str] = set()
    threads: set[int] = set()
    real = os.open

    def record(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        if folders[fd].startswith(f"{repo}/"):
            opened.add(folders[fd].removeprefix(f"{repo}/"))
            threads.add(threading.get_ident())
        return fd

    async def loop() -> int:
        return threading.get_ident()

    client.app.app.add_api_route("/loop", loop)  # type: ignore[attr-defined]
    monkeypatch.setattr(os, "open", record)
    for path in ("/", "/inbox", "/inbox/count", "/audit", "/projects/add", "/projects/1/remove"):
        opened.clear()
        assert client.get(path).status_code == 200
        also = {EVENTS} if path == "/audit" else set()
        assert opened == {".factory", ".factory/001-a", STATUS, SPEC} | also
    monkeypatch.undo()
    assert client.get("/loop").json() not in threads


def test_the_page_reads_the_tasks_once(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = reader.board

    def recorded(path: str) -> Any:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(reader, "board", recorded)
    for path in SCREENS:
        calls.clear()
        client.get(path)
        assert calls == [str(repo)]


# AC-25: a person checks the layout


def test_long_text_wraps() -> None:
    assert OURS[".rows>li>div"].items() >= {"min-width": "0", "overflow-wrap": "anywhere"}.items()
    assert OURS[".text"] == {"white-space": "pre-wrap", "overflow-wrap": "anywhere"}
