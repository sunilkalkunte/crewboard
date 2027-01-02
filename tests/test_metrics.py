"""The Metrics page: its pickers, period, counts, states and list. The numbers are those of the F15 spec.

What happens only in the browser, and the layout, were left to a person.
"""

import logging
import os
import re
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app import metrics, reader, web
from app.views import WHY
from tests.test_access import csrf, new_client, sign_in
from tests.test_board import registered, save
from tests.test_live import SCRIPT
from tests.test_reader import GOOD
from tests.test_reader import line as raw
from tests.test_repos import NOT_BUILT, PANEL, text
from tests.test_setup import EVENTS, write
from tests.test_shell import OURS, Outline
from tests.test_task import (
    BAD_TIMES,
    at,
    built,
    checks,
    gate,
    local,
    log,
    merge,
    spec,
    verdict,
)

ROOT = Path(__file__).parent.parent
LINE = "How swfactory is doing on one repository. Nothing here describes a person."
UNKNOWN = "The repository or time range in the address was not recognised, so the default is shown."
NONE_YET = "No finished tasks yet"
NONE_NOW = "No finished tasks in this period"
READ = " in what Crewboard could read"
LEAD, FIRST = "Lead time", "First-round pass rate"
Events = list[dict[str, Any]]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "code/ledger-web")


def show(client: TestClient, **choices: str) -> str:
    response = client.get("/metrics", params=choices or None)
    assert response.status_code == 200
    return response.text.split("</header>")[1]


def everything(client: TestClient, **choices: str) -> str:
    """All time, because most of the events here have a fixed date."""
    return show(client, **{"range": "all", **choices})


def words(part: str) -> str:
    return text(f"</header>{part}")


def cards(page: str) -> dict[str, str]:
    found = re.findall(r'<section class="card metric".*?</section>', page, re.DOTALL)
    return {re.findall(r"<h2[^>]*>(.*?)</h2>", card)[0]: card for card in found}


def value(page: str) -> str:
    [found] = re.findall(r'<p class="value">(.*?)</p>', cards(page)[FIRST])
    return found


def counts(page: str) -> list[str]:
    return re.findall(r"<li>(.*?)</li>", cards(page)[FIRST])


def rows(page: str) -> list[list[str]]:
    body = page.split("<tbody>")[1].split("</tbody>")[0]
    return [
        [words(cell) for cell in re.findall(r"<td.*?</td>", row, re.DOTALL)]
        for row in re.findall(r"<tr>.*?</tr>", body, re.DOTALL)
    ]


def links(part: str) -> dict[str, str]:
    return {words(shown): address.replace("&amp;", "&") for address, shown in re.findall(
        r'<a [^>]*?href="([^"]*)"[^>]*>(.*?)</a>', part, re.DOTALL)}  # fmt: skip


def summary(page: str) -> str:
    [found] = re.findall(r'<p role="status".*?</p>', page, re.DOTALL)
    return words(found)


def chosen(page: str) -> tuple[str, str]:
    """The repository and the range that are shown as chosen."""
    repos = re.findall(r'<option value="[^"]*" selected>(.*?)</option>', page)
    ranges = re.findall(r'<a [^>]*aria-current="true"[^>]*>(.*?)</a>', page, re.DOTALL)
    assert len(repos) == len(ranges) == 1
    return repos[0], words(ranges[0])


def on(days: int) -> str:
    """Noon, this many days ago."""
    noon = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    return (noon - timedelta(days=days)).astimezone().isoformat()


def finished(task: str, when: float | str = 900, *before: dict[str, Any]) -> Events:
    """A task whose only round passed, unless other events are given."""
    events = list(before) or [built(0), *checks(10, "a")]
    return [{**event, "task": task} for event in [*events, gate(when)]]


def many(number: int, when: float | str = 900) -> Events:
    return [event for count in range(number) for event in finished(f"{count:03}-x", when)]


# AC-1


def test_the_page(client: TestClient, repo: Path, tmp_path: Path) -> None:
    registered(client, tmp_path / "alpha")
    page = show(client)
    assert "<h1>Metrics</h1>" in page and f">{LINE}</p>" in page and NOT_BUILT not in page
    found = Outline(page).found
    assert [shown for tag, _, shown in found if tag == "label"] == ["Repository"]
    assert [shown for tag, _, shown in found if tag == "button"] == ["Apply"]
    [form] = [attrs for tag, attrs, _ in found if tag == "form"]
    assert (form["method"], form["action"]) == ("get", "/metrics")
    options = re.findall(r'<option value="(\d+)"[^>]*>(.*?)</option>', page)
    assert options == [("2", "alpha"), ("1", "ledger-web")]
    group = page.split('<div class="ranges" role="group" aria-label="Time range">')[1].split("</div>")[0]
    assert list(links(group)) == ["✓ Last 30 days", "Last 90 days", "All time"]
    assert chosen(page) == ("alpha", "✓ Last 30 days")


def test_first_run(client: TestClient) -> None:
    page = show(client, repo="1", range="x")
    assert "<h1>Metrics</h1>" in page and PANEL in page
    assert not re.search(r"<(form|select|table)\b|last updated|finished task|not recognised", page)


def test_repos_with_the_same_name(client: TestClient, tmp_path: Path) -> None:
    folders = [registered(client, tmp_path / name / "same") for name in ("two", "one")]
    page = show(client)
    assert chosen(page)[0] == f"same · {folders[1]}"
    assert f"same · {folders[0]}</option>" in page


# AC-2


def test_choices_are_kept(client: TestClient, repo: Path, tmp_path: Path) -> None:
    other = registered(client, tmp_path / "alpha")
    log(repo, *many(2))
    log(other, *many(3))
    page = show(client, repo="1", range="90")
    assert chosen(page) == ("ledger-web", "✓ Last 90 days")
    assert '<input type="hidden" name="range" value="90">' in page
    ranges = page.split('aria-label="Time range">')[1].split("</div>")[0]
    assert list(links(ranges).values()) == [
        f"/metrics?repo=1&range={name}" for name in ("30", "90", "all")
    ]
    assert value(everything(client, repo="1")) == "2 of 2"
    assert value(everything(client, repo="2")) == value(everything(client)) == "3 of 3"
    assert UNKNOWN not in page and UNKNOWN not in show(client, repo="", range="")


@pytest.mark.parametrize("bad", ["9", "01", "s3cret<b>", " ", "ledger-web", "30 ", "ALL", "\0"])
def test_unrecognised_choices(client: TestClient, repo: Path, tmp_path: Path, bad: str) -> None:
    registered(client, tmp_path / "alpha")
    for choices, expected in [
        ({"repo": bad, "range": "90"}, ("alpha", "✓ Last 90 days")),
        ({"repo": "1", "range": bad}, ("ledger-web", "✓ Last 30 days")),
        ({"repo": bad, "range": bad}, ("alpha", "✓ Last 30 days")),
    ]:
        page = show(client, **choices)
        assert UNKNOWN in page and chosen(page) == expected and "s3cret" not in page


# AC-3


def test_the_days_of_a_range(client: TestClient, repo: Path) -> None:
    days = {"001-a": 0, "002-b": 29, "003-c": 30, "004-d": 89, "005-e": 90, "006-f": -1}
    log(repo, *(event for task, ago in days.items() for event in finished(task, on(ago))))
    newest = ["006-f", "001-a", "002-b", "003-c", "004-d", "005-e"]
    for name, tasks in (("30", newest[1:3]), ("90", newest[1:5]), ("all", newest)):
        page = show(client, range=name, list="open")
        assert [row[0] for row in rows(page)] == tasks
        assert value(page) == f"{len(tasks)} of {len(tasks)}"
        assert "cannot be used" not in page


def test_a_task_is_dated_by_its_latest_gate(client: TestClient, repo: Path) -> None:
    log(repo, *finished("001-a", on(50)), {**gate(on(3))}, *finished("002-b", on(3)), {**gate(on(40)), "task": "002-b"})
    page = show(client, list="open")
    assert [row[0] for row in rows(page)] == ["001-a"]


@pytest.mark.parametrize("bad", BAD_TIMES)
def test_unusable_gate_times(client: TestClient, repo: Path, bad: str) -> None:
    log(repo, *finished("001-a", bad), *finished("002-b", bad), *finished("003-c", on(1)))
    for name, count in (("30", 1), ("90", 1), ("all", 3)):
        page = show(client, range=name, list="open")
        assert value(page) == f"{count} of {count}"
        assert "Tasks whose finish time cannot be used: 2. They are counted in All time only." in page
    assert [row[0] for row in rows(page)] == ["003-c", "002-b", "001-a"]


# AC-4


def test_the_summary(client: TestClient, repo: Path) -> None:
    log(repo, *many(2, on(1)))
    today = datetime.now()

    def day(ago: int) -> str:
        found = today - timedelta(days=ago)
        return f"{found.day} {found:%B %Y}"

    for name, period in [
        ("30", f"{day(29)} to {day(0)}"), ("90", f"{day(89)} to {day(0)}"), ("all", "All time"),
    ]:  # fmt: skip
        found = re.fullmatch(
            rf"ledger-web · {period} · 2 finished tasks Metrics last updated (.*?)\."
            r" Connection lost, so they may be out of date\.",
            summary(show(client, range=name)),
        )
        assert found
        read = datetime.strptime(found[1], "%d %B %Y, %H:%M")
        assert abs((read - today).total_seconds()) < 120
    log(repo, *many(1, on(1)))
    assert "· 1 finished task Metrics" in summary(show(client))


# AC-5, AC-6


A, B = checks(10, "a"), checks(200, "b")
FAILED_A, FAILED_B = checks(10, "a", "failed"), checks(200, "b", "failed")
PASSED = "passed in round"


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        (A, f"{PASSED} 1"),
        ([*A, verdict(30, "code", "pass", "a"), verdict(40, "security", "escalate", "a")], f"{PASSED} 1"),
        ([*A, verdict(30, "approver", "escalate", "a")], f"{PASSED} 1"),
        *(([*A, verdict(30, actor, "changes", "a")], "did not pass in 1 round")
          for actor in ("security", "code", "ux", "approver")),
        # The latest verdict of a reviewer counts, also when an earlier line has the same words.
        ([*A, verdict(30, "code", "changes", "a"), verdict(40, "code", "pass", "a")], f"{PASSED} 1"),
        ([*A, verdict(30, "code", "pass", "a"), verdict(40, "code", "changes", "a"),
          verdict(50, "code", "pass", "a")], f"{PASSED} 1"),
        ([*A, verdict(30, "code", "changes", "a"), verdict(40, "ux", "pass", "a")],
         "did not pass in 1 round"),
        (FAILED_A, "did not pass in 1 round"),
        (checks(10, "a", None), "did not pass in 1 round"),
        ([*FAILED_A, *checks(50, "a")], f"{PASSED} 1"),
        ([*A, *checks(50, "a", "failed")], "did not pass in 1 round"),
        ([*A, *B], f"{PASSED} 2"),
        ([*FAILED_A, *B, verdict(300, "code", "changes", "a")], f"{PASSED} 2"),
        ([*A, *FAILED_B], "did not pass in 2 rounds"),
        ([*A, verdict(30, "code", "changes", "a"), *B, *checks(300, "c")], f"{PASSED} 3"),
        ([*A, *B, *checks(300, "c"), *checks(400, "d")], f"{PASSED} 4"),
        # The last round is the last commit in the order first seen.
        ([*A, *FAILED_B, *checks(300, "a")], "did not pass in 2 rounds"),
        # Only what follows the latest build before the gate counts.
        ([*FAILED_A, built(100), *B], f"{PASSED} 1"),
        ([built(0), *A, verdict(30, "code", "changes", "a"), built(100), *A], f"{PASSED} 1"),
        ([*A, built(100)], "not recorded, left out"),
        ([spec()], "not recorded, left out"),
        ([A[1]], "not recorded, left out"),
        # Without a commit, it cannot be told which round it is.
        ([{**event, "commit": None} for event in A], "not recorded, left out"),
    ],
)  # fmt: skip
def test_rounds(client: TestClient, repo: Path, events: Events, expected: str) -> None:
    log(repo, *events, gate(900))
    assert [row[4] for row in rows(everything(client, list="open"))] == [expected]
    # What is logged twice counts once.
    log(repo, *(one for event in [*events, gate(900)]
                for one in [event] * (2 if event["action"] == "verdict" else 1)))  # fmt: skip
    assert [row[4] for row in rows(everything(client, list="open"))] == [expected]


def test_what_follows_the_latest_gate(client: TestClient, repo: Path) -> None:
    after = [verdict(950, "code", "changes", "a"), built(960), *checks(970, "z", "failed")]
    log(repo, *A, gate(900), *after)
    assert [row[4] for row in rows(everything(client, list="open"))] == [f"{PASSED} 1"]
    log(repo, *A, gate(900), *after, gate(999))
    assert [row[4] for row in rows(everything(client, list="open"))] == ["did not pass in 1 round"]


def test_the_counts(client: TestClient, repo: Path) -> None:
    log(
        repo, *finished("001-a"), *finished("002-b"), *finished("003-c", 900, *A, *B),
        *finished("004-d", 900, *FAILED_A), *finished("005-e", 900, spec()),
        *({**event, "task": "006-f"} for event in A), *finished("Not-valid"),
    )  # fmt: skip
    page = everything(client)
    assert value(page) == "2 of 4"
    assert counts(page) == [
        "Passed in round 1: 2", "Passed in round 2: 1", "Passed in round 3: 0", "Did not pass: 1",
    ]  # fmt: skip
    assert "Not recorded, left out: 1." in cards(page)[FIRST]
    assert "5 finished tasks" in summary(page)
    four = [*A, *B, *checks(300, "c"), *checks(400, "d")]
    log(repo, *finished("001-a", 900, *four))
    assert counts(everything(client))[2:] == [
        "Passed in round 3: 0", "Passed in round 4: 1", "Did not pass: 0",
    ]  # fmt: skip
    assert "left out" not in everything(client)


def test_nothing_recorded(client: TestClient, repo: Path) -> None:
    log(repo, *finished("001-a", 900, spec()))
    page = everything(client)
    assert value(page) == "—" and "Not recorded, left out: 1." in cards(page)[FIRST]
    assert counts(page)[0] == "Passed in round 1: 0"


# AC-7, AC-8, AC-9


def test_the_cards(client: TestClient, repo: Path) -> None:
    log(repo, *many(12), merge(1000), merge(1001, "person"))
    page = everything(client)
    found = cards(page)
    assert list(found) == [LEAD, FIRST]
    assert (
        "Tasks that passed in round 1: local checks passed and no reviewer asked for changes. "
        "A reviewer escalating does not count against a round. A task has at most 3 rounds."
    ) in found[FIRST]
    assert "Shown as a count, with no change from the previous period." in found[FIRST]
    assert words(found[LEAD]) == (
        "Lead time No data Data missing No merged task in this period. "
        "Shown with no change from the previous period. Time from approving the spec to merging. "
        "How this is calculated: each task's time starts at the latest approval of its spec at or "
        "before the merge, and ends at the merge time that GitHub reported. Lead time is the median "
        "of these times: the middle value, or the mean of the middle two."
    )
    assert '<span class="chip idle">Data missing</span>' in found[LEAD] and not links(found[LEAD])
    assert "%" not in page


# AC-10, AC-11


def test_the_list(client: TestClient, repo: Path) -> None:
    save(repo, spec="# A <b>title")
    save(repo, "002-b")
    write(repo, ".factory/003-c/spec.md", "# No status")
    log(
        repo, *finished("001-a", 900), *finished("002-b", 1000, *FAILED_A),
        *finished("003-c", 800, spec()), *finished("004-d", 700),
        merge(1100), {**merge(1100, "person"), "task": "002-b"},
        {**merge(1200, result="not merged"), "task": "002-b"},
    )  # fmt: skip
    page = everything(client)
    assert "<table" not in page and "Close list" not in page
    address = links(page)["See the 3 tasks counted"]
    assert address == "/metrics?repo=1&range=all&list=open#counted"
    page = client.get(address).text.split("</header>")[1]
    assert re.findall(r'<th scope="col">(.*?)</th>', page) == [
        "Task", "Title", "Finished", "Outcome", "Rounds",
    ]  # fmt: skip
    assert rows(page) == [
        ["002-b", "002-b", local(at(1000)), "No merge recorded", "did not pass in 1 round"],
        ["001-a", "A <b>title", local(at(900)), "Merged", "passed in round 1"],
        ["003-c", "003-c", local(at(800)), "No merge recorded", "not recorded, left out"],
        ["004-d", "004-d", local(at(700)), "No merge recorded", "passed in round 1"],
    ]
    assert links(page)["Close list"] == "/metrics?repo=1&range=all"
    assert "<table" not in everything(client, list="x")


def test_the_button(client: TestClient, repo: Path) -> None:
    log(repo, *finished("001-a"), *finished("002-b", 900, spec()))
    assert "See the 1 task counted" in links(everything(client))
    log(repo, *finished("002-b", 900, spec()))
    page = everything(client, list="open")
    assert "See the tasks left out" in links(page) and len(rows(page)) == 1
    page = show(client, list="open")
    assert "See the" not in page and "<table" not in page


def test_equal_times(client: TestClient, repo: Path) -> None:
    log(repo, *many(3))
    assert [row[0] for row in rows(everything(client, list="open"))] == ["002-x", "001-x", "000-x"]


# AC-12, AC-13


def test_too_few_tasks(client: TestClient, repo: Path) -> None:
    for number, shown in ((1, "1 finished task"), (9, "9 finished tasks")):
        log(repo, *many(number))
        page = everything(client)
        assert '<span class="chip idle">Too few tasks</span>' in page
        few = (
            f"Only {shown} in this period. Rates are shown as counts, "
            "with no change from the previous period."
        )
        assert few in page
    log(repo, *many(10))
    assert "Too few" not in everything(client)


def test_none_in_the_period(client: TestClient, repo: Path) -> None:
    log(repo, *many(2))
    page = show(client)
    assert f"{NONE_NOW}." in page and NONE_YET not in page and "Too few" not in page
    assert value(page) == "—" and chosen(page) == ("ledger-web", "✓ Last 30 days")
    assert "0 finished tasks" in summary(page)


@pytest.mark.parametrize("events", [None, [], [spec(), *A]])
def test_none_yet(client: TestClient, repo: Path, events: Events | None) -> None:
    if events is not None:
        log(repo, *events)
    for page in (show(client), everything(client, list="open")):
        assert f"<h2>{NONE_YET}</h2>" in page and NONE_NOW not in page
        assert "Metrics appear after the first gate result on this repository." in page
        assert links(page)["Go to board"] == "/"
        assert not cards(page) and "<table" not in page


# AC-14


def test_what_cannot_be_read(client: TestClient, repo: Path, tmp_path: Path) -> None:
    write(repo, EVENTS, "").unlink()
    (repo / EVENTS).symlink_to("/etc/hosts")

    def refused(path: str, reason: str) -> None:
        page = show(client, list="open")
        [part] = re.findall(r'<section class="card unread".*?</section>', page, re.DOTALL)
        assert words(part) == f"Could not be read ledger-web {path} {reason}"
        assert not cards(page) and "finished task" not in page and "<table" not in page
        assert "Metrics last updated" in page and chosen(page)[0] == "ledger-web"

    refused(EVENTS, WHY["link"])
    repo.rename(tmp_path / "gone")
    refused(str(repo), WHY["gone"])


def test_lines_that_are_not_used(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unused = b"\n".join([b"x", b"x", raw(version=2), b"{}", GOOD, b'{"s3cret'])
    write(repo, EVENTS, unused)
    page = show(client)
    assert (
        "Lines of the event log that could not be used: 2 broken, 1 of an unsupported version, "
        "1 unexpected, 1 half-written at the end."
    ) in words(page)
    assert f"<h2>{NONE_YET}{READ}.</h2>" in page and "s3cret" not in page
    log(repo, *many(1))
    with (repo / EVENTS).open("a") as file:
        file.write("x\n")
    page = show(client)
    assert f"{NONE_NOW}{READ}." in page and f"{NONE_NOW}." not in page
    assert "could not be used: 1 broken." in words(page)
    monkeypatch.setattr(reader, "LINES", 1)
    assert "Older lines of the event log that were not read: 4." in words(show(client))


# AC-15


def test_text_is_escaped(
    client: TestClient, tmp_path: Path, data_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    nasty = "<script>alert(1)</script>\"&'"
    repo = registered(client, tmp_path / "<img src=x>\"&'")
    save(repo, spec=f"# s3cret{nasty}")
    log(repo, *({**event, "model": nasty} for event in [*A, gate(nasty), merge(nasty, "person", nasty)]))
    page = everything(client, list="open")
    assert "<script" not in page and "<img" not in page
    assert rows(page)[0][1:3] == [f"s3cret{nasty}", nasty]
    assert page.count(str(escape(nasty))) == 2
    assert str(escape(repo.name)) in page
    assert not re.search(r"\sstyle=|\son\w+=", page) and "Dana" not in page
    assert "s3cret" not in caplog.text
    assert b"s3cret" not in (data_folder / "crewboard.db").read_bytes()


def test_the_page_only_reads(client: TestClient, repo: Path) -> None:
    assert client.post("/metrics", data={"csrf": csrf(client, "/")}).status_code == 405
    client.cookies.clear()
    assert client.get("/metrics").headers["location"] == "/sign-in"


def test_what_is_read(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, spec="# Title")
    log(repo, *many(1))
    write(repo, ".factory/001-a/round-1/checks.json", "{}")
    opened: list[str] = []
    threads: set[int] = set()
    real = os.open

    def recorded(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        opened.append(path)
        threads.add(threading.get_ident())
        return real(path, flags, *args, dir_fd=dir_fd)

    async def loop() -> int:
        return threading.get_ident()

    client.app.app.add_api_route("/loop", loop)  # type: ignore[attr-defined]
    repos = [web.Repo(1, "a", str(repo)), web.Repo(2, "b", "/s3cret")]
    folders = {"/", ".", *repo.parts[1:], ".factory", "events.jsonl"}
    with monkeypatch.context() as patched:
        patched.setattr(os, "open", recorded)
        metrics.metrics(repos, {"range": "all"})
        assert set(opened) == folders
        metrics.metrics(repos, {"range": "all", "list": "open"})
        assert set(opened) == folders | {"001-a", "status.json", "spec.md"}
        threads.clear()
        show(client)
    assert threads and client.get("/loop").json() not in threads


# AC-16: a person checks what the script does


def test_the_page_is_not_replaced(client: TestClient, repo: Path) -> None:
    page = client.get("/metrics").text
    assert "htmx" not in page and '<script src="/static/live.js" type="module"></script>' in page
    assert not re.search(r'id="(board|inbox|task|spec)"|repo-form', page)
    [note] = re.findall(r'<span id="outdated" hidden>(.*?)</span>', page)
    assert note.strip() == "Connection lost, so they may be out of date."


def test_the_lost_connection_sentence() -> None:
    lose = SCRIPT.split("function lose() {")[1].split("\n}")[0]
    restore = SCRIPT.split("function restore() {")[1].split("\n}")[0]
    assert "if (outdated) outdated.hidden = false;" in lose
    assert "if (outdated) outdated.hidden = true;" in restore


# AC-17: a person checks the layout


def test_the_table_scrolls_in_its_own_area(client: TestClient, repo: Path) -> None:
    log(repo, *many(1))
    page = everything(client, list="open")
    assert '<div class="counted" role="region" aria-label="Tasks counted" tabindex="0">' in page
    assert OURS[".counted"]["overflow-x"] == "auto"
    ids = re.findall(r'\sid="([^"]+)"', page)
    assert len(ids) == len(set(ids)) and "counted" in ids


# AC-18


def test_the_readme() -> None:
    row = (
        "| Metrics | Lead time, as a median, and first-round pass rate, as a count, for one repository, "
        "with the tasks counted. The other measures are not built |"
    )
    assert row in (ROOT / "README.md").read_text()
