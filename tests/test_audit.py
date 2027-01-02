"""The Audit page: its records, order, filters, states and "History" links. Numbers: F13 spec.

What happens only in the browser, and the layout, were left to a person.
"""

import html
import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app import audit, reader, web
from app.detail import LABELS, moment
from app.reader import EventLog, Problem
from app.views import WHY
from tests.test_access import csrf, new_client, sign_in
from tests.test_board import registered, save
from tests.test_live import SCRIPT
from tests.test_reader import EVENT, GOOD
from tests.test_reader import line as raw
from tests.test_repos import NOT_BUILT, PANEL, add, remove, text
from tests.test_setup import CONFIG, EVENTS, write
from tests.test_shell import OURS, Outline
from tests.test_task import (
    BAD_TIMES,
    at,
    built,
    checks,
    local,
    log,
    merge,
    one,
    spec,
    verdict,
)

NO_MATCH = "No events match these filters."
NO_MATCH_READ = "No events match these filters in what Crewboard could read."
UNKNOWN = "A filter in the address was not recognised and is not applied."
NEWEST = "Only the newest 500 matching events are shown."
MODEL = "Model is the model the config asked for, not one confirmed to have run."
ADDED, REMOVED = "Added repository", "Removed repository"
TASK = "/repos/1/tasks/001-a"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "code/ledger-web")


def show(client: TestClient, address: str = "/audit", **filters: str) -> str:
    response = client.get(address, params=filters or None)
    assert response.status_code == 200
    return response.text.split("</header>")[1]


def rows(page: str) -> list[list[str]]:
    """The text of the cells of each row."""
    body = page.split("<tbody>")[1].split("</tbody>")[0]
    return [
        [text(f"</header>{cell}") for cell in re.findall(r"<td.*?</td>", row, re.DOTALL)]
        for row in re.findall(r"<tr>.*?</tr>", body, re.DOTALL)
    ]


def events(page: str) -> list[list[str]]:
    """The rows that are not Crewboard's own."""
    return [row for row in rows(page) if row[1] not in (ADDED, REMOVED)]


def choices(page: str, name: str) -> dict[str, str]:
    [found] = re.findall(rf'<select id="filter-{name}" name="{name}".*?</select>', page, re.DOTALL)
    options = re.findall(r'<option value="([^"]*)"[^>]*>(.*?)</option>', found)
    return {html.unescape(key): html.unescape(shown) for key, shown in options}


def chosen(page: str) -> dict[str, str]:
    """The choices that the selects show."""
    found = {}
    for name in ("repo", "task", "who"):
        options = choices(page, name)
        part = page.split(f'id="filter-{name}"')[1].split("</select>")[0]
        marked = re.findall(r'<option value="([^"]*)" selected>', part)
        assert len(marked) <= 1
        found[name] = options[html.unescape(marked[0]) if marked else ""]
    return found


def status(page: str) -> str:
    [found] = re.findall(r'<p role="status"[^>]*>(.*?)</p>', page, re.DOTALL)
    return " ".join(found.split())


def count(page: str) -> str:
    return status(page).split(" · ")[0]


def links(part: str) -> list[dict[str, str | None]]:
    return [attrs for tag, attrs, _ in Outline(part).found if tag == "a"]


def rename(data_folder: Path, person: str, number: int = 1) -> None:
    db = sqlite3.connect(data_folder / "crewboard.db")
    with db:
        db.execute("UPDATE actions SET person = ? WHERE id = ?", (person, number))
    db.close()


def date(data_folder: Path, when: str) -> None:
    """Gives every recorded action this time."""
    db = sqlite3.connect(data_folder / "crewboard.db")
    with db:
        db.execute("UPDATE actions SET at = ?", (when,))
    db.close()


# AC-1


def test_the_page(client: TestClient, repo: Path) -> None:
    log(repo, spec())
    page = client.get("/audit").text
    assert "<title>Crewboard: Audit</title>" in page and "<h1>Audit history</h1>" in page
    assert NOT_BUILT not in page and page.count("Export CSV") == 1
    heads = re.findall(r'<th scope="col">(.*?)</th>', page)
    assert heads == ["Time", "Event", "Task", "Who", "Model", "Commit", "Result"]
    client.cookies.clear()
    assert client.get("/audit").headers["location"] == "/sign-in"


# AC-2


def test_the_order_is_that_of_the_moments(client: TestClient, repo: Path) -> None:
    times = [  # the latest first
        "2026-01-01T09:00:00-05:00", "2026-01-01T10:00:00.5Z", "2026-01-01T10:00:00Z",
        "2026-01-01T14:30:00+05:30", "2025-12-31T23:59:59Z",
    ]  # fmt: skip
    for given in (times, times[::-1]):
        log(repo, *map(spec, given))
        assert [row[0] for row in events(show(client))] == list(map(local, times))


@pytest.mark.parametrize("bad", BAD_TIMES)
def test_unusable_times_come_last(client: TestClient, repo: Path, bad: str) -> None:
    log(repo, one(bad, "gate", "gate", "1"), spec("0002-02-01T00:00:00Z"), one(bad, "gate", "gate", "2"))
    found = rows(show(client))
    assert [row[1] for row in found] == [ADDED, LABELS["spec_written"], "Gate", "Gate"]
    assert [(row[0], row[6]) for row in found[2:]] == [(bad, "2"), (bad, "1")]


def test_equal_times(client: TestClient, tmp_path: Path, data_folder: Path) -> None:
    folders = [registered(client, tmp_path / name) for name in ("two/same", "one/same", "x/alpha")]
    date(data_folder, at(0))
    for folder in folders:
        log(folder, one(0, "gate", "gate", "1"), one("2026-01-01T11:00:00+01:00", "gate", "gate", "2"))
    for _ in range(2):
        found = [(row[2].split(" ", 1)[1], row[6]) for row in rows(show(client))]
        assert found == [
            (label, result)
            for label in ("alpha", f"same · {folders[1]}", f"same · {folders[0]}")
            for result in ("2", "1", "Done")
        ]


# AC-3


def test_event_names(client: TestClient, repo: Path) -> None:
    for action, label in LABELS.items():
        log(repo, one(0, "checks", action))
        assert [row[1] for row in events(show(client))] == [label]
    log(repo, one(0, "session", "spec_written"))
    assert events(show(client))[0][1] == "Spec file changed (by session)"


def test_a_hand_merge_says_when_it_was_noticed(client: TestClient, repo: Path) -> None:
    note = "This is when swfactory noticed the merge."
    log(repo, merge(0, "person"))
    assert events(show(client))[0][1] == f"Merge {note} Merge time: Data missing"
    for other in (merge(0), merge(0, "person", "not merged"), one(0, "person", "approval", "merged")):
        log(repo, other)
        assert note not in show(client)


# AC-4


def test_the_cells(client: TestClient, repo: Path) -> None:
    log(repo, {**one(0, "code", "verdict", "pass", "0123456789"), "model": "strong"})
    page = show(client)
    assert events(page) == [
        [local(at(0)), "Verdict", "001-a ledger-web", "Code agent", "strong", "0123456", "pass"]
    ]
    assert MODEL in page
    for absent in (None, ""):
        log(repo, {**one(0, "code", "verdict", "", absent, task=""), "model": absent})
        assert events(show(client))[0][2:] == ["— ledger-web", "Code agent", "—", "—", "—"]


@pytest.mark.parametrize(
    ("result", "kind"),
    [
        *((word, "ok") for word in ("pass", "passed", "merged")),
        *((word, "bad") for word in ("changes", "failed")),
        *((word, "need") for word in ("escalate", "needs human")),
        *((word, "idle") for word in ("would merge", "not merged", "recorded", "PASS", "ok")),
    ],
)
def test_result_chips(client: TestClient, repo: Path, result: str, kind: str) -> None:
    log(repo, one(0, "gate", "gate", result))
    assert f'<span class="chip {kind}">{result}</span>' in show(client)


# AC-5, AC-15


ACTORS = {
    "person": "person terminal",
    "spec-writer": "Spec writer agent", "security": "Security agent", "code": "Code agent",
    "ux": "UX agent", "approver": "Approver agent",
    "session": "Session system", "checks": "Checks system", "gate": "Gate system",
    "publish": "Publish system",
}  # fmt: skip


def test_who(client: TestClient, repo: Path, data_folder: Path) -> None:
    log(repo, *(one(0, actor, "ci") for actor in ACTORS))
    registered(client, repo.parent / "other")
    for number, name in enumerate(("person", "gate"), 1):
        rename(data_folder, name, number)
    page = show(client)
    assert [row[3] for row in events(page)] == list(ACTORS.values())[::-1]
    part = page.split('id="filter-who"')[1].split("</select>")[0]
    groups = {
        label: re.findall(r">([^<>]+)</option>", found)
        for label, found in re.findall(r'<optgroup label="(\w+)">(.*?)</optgroup>', part, re.DOTALL)
    }
    assert groups == {
        "People": ["gate", "person", "person (terminal)"],
        "Agents": ["Spec writer", "Security", "Code", "UX", "Approver"],
        "System": ["Session", "Checks", "Gate", "Publish"],
    }
    options = choices(page, "who")
    assert options.pop("") == "Everyone"
    assert len(options) == 12  # equal names do not share a value
    found = [[row[3] for row in rows(show(client, who=key))] for key in options]
    assert found == [["gate person"], ["person person"], *([shown] for shown in ACTORS.values())]


# AC-6


def test_duplicate_verdicts(client: TestClient, repo: Path, tmp_path: Path) -> None:
    other = registered(client, tmp_path / "other")
    log(
        repo,
        verdict(30, "code", "pass", "a"), {**verdict(5, "code", "pass", "a"), "task": "002-b"},
        verdict(20, "code", "pass", "a"), verdict(25, "code", "pass", "b"),
        verdict(26, "ux", "pass", "a"), verdict(27, "code", "changes", "a"),
        {**built(40), "task": "002-b"}, verdict(50, "code", "pass", "a"),
        built(60), verdict(70, "code", "pass", "a"), verdict(70, "code", "pass", "a"),
        *[checks(80, "a")[0]] * 2,
    )  # fmt: skip
    log(other, verdict(20, "code", "pass", "a"))
    page = show(client)
    times = [80, 80, 70, 60, 40, 27, 26, 25, 20, 20, 5]
    assert [row[0] for row in events(page)] == [local(at(time)) for time in times]
    assert count(page) == "13 of 13 events"


# AC-7, AC-8


def test_crewboards_own_actions(client: TestClient, repo: Path) -> None:
    remove(client, 1)
    found = rows(show(client))
    assert [row[1:] for row in found] == [
        [event, "— ledger-web · removed", "Dana Okafor person", "—", "—", "Done"]
        for event in (REMOVED, ADDED)
    ]
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", row[0]) for row in found)


def test_a_repo_that_is_added_again(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log(repo, spec())
    remove(client, 1)
    calls: list[str] = []
    real = reader.enter

    def recorded(path: str) -> int:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(reader, "enter", recorded)
    assert [row[1] for row in rows(show(client))] == [REMOVED, ADDED] and calls == []
    add(client, repo)
    page = show(client)
    repos = choices(page, "repo")
    assert list(repos) == ["", "2", "1"]
    assert repos["2"] == f"ledger-web · {repo}"
    assert re.fullmatch(rf"ledger-web · {repo} · removed \d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d", repos["1"])
    assert list(choices(page, "task")) == ["", "2-001-a"]
    assert [row[1] for row in rows(show(client, repo="2"))] == [ADDED, LABELS["spec_written"]]
    found = rows(show(client, repo="1"))
    assert [row[1] for row in found] == [REMOVED, ADDED]
    assert all(row[2] == f"— {repos['1']}" for row in found)


# AC-9, AC-10


def test_the_newest_500(client: TestClient, repo: Path) -> None:
    old = one(0, "gate", "gate", "old", task="002-b")
    log(repo, old, *(one(number, "checks", "ci", str(number)) for number in range(1, 500)))
    page = show(client)
    assert count(page) == "501 of 501 events" and NEWEST in page
    assert len(rows(page)) == 500 and events(page)[0][6] == "499" and events(page)[-1][6] == "1"
    page = show(client, task="1-002-b")
    assert count(page) == "1 of 501 events" and NEWEST not in page
    assert [row[6] for row in rows(page)] == ["old"]
    page = show(client, repo="1", task="1-001-a")
    assert count(page) == "499 of 501 events" and len(rows(page)) == 499
    log(repo, old, *(one(number, "checks", "ci") for number in range(1, 499)))
    page = show(client)
    assert count(page) == "500 of 500 events" and len(rows(page)) == 500 and NEWEST not in page


def test_the_status_line(client: TestClient, repo: Path) -> None:
    page = show(client)
    pattern = r"1 of 1 event · read (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) · newest first"
    when = re.fullmatch(pattern, status(page))
    assert when and abs((datetime.now() - datetime.fromisoformat(when[1])).total_seconds()) < 60
    assert count(show(client, who="actor:gate")) == "0 of 1 event"


# AC-11, AC-12


def test_the_form(client: TestClient, repo: Path) -> None:
    log(repo, spec())
    page = show(client)
    [form] = re.findall(r"<form.*?</form>", page, re.DOTALL)
    found = Outline(form).found
    assert found[0][1]["action"] == "/audit" and found[0][1]["method"] == "get"
    labels = {attrs["for"]: shown for tag, attrs, shown in found if tag == "label"}
    assert labels == {
        "filter-repo": "Repository", "filter-task": "Task", "filter-who": "Person or agent",
    }  # fmt: skip
    # Firefox would otherwise keep a choice that was not applied through a reload.
    assert [attrs["autocomplete"] for tag, attrs, _ in found if tag == "select"] == ["off"] * 3
    assert chosen(page) == {"repo": "All repositories", "task": "All tasks", "who": "Everyone"}
    assert [shown for tag, _, shown in found if tag == "button"] == ["Apply"]
    after = [(attrs["href"], shown) for tag, attrs, shown in found if tag == "a"]
    assert after == [("/audit", "Clear filters"), ("/audit/export", "Export CSV")]
    assert "disabled" not in form and "onchange" not in form
    empty = show(client, "/audit?repo=&task=&who=")
    assert rows(empty) == rows(page) and UNKNOWN not in empty


def test_apply_works_while_the_connection_is_lost() -> None:
    handler = SCRIPT.split('addEventListener("submit", (event) => {')[1].split("\n});")[0]
    assert 'else if (lost && event.target.method !== "get") event.preventDefault();' in handler


def test_the_filters_combine(client: TestClient, repo: Path, tmp_path: Path) -> None:
    other = registered(client, tmp_path / "other")
    for folder in (repo, other):
        log(folder, *(one(0, actor, "ci", task=task)
                      for task in ("001-a", "002-b") for actor in ("gate", "checks")))  # fmt: skip
    for filters, number in [
        ({"repo": "1"}, 5), ({"task": "1-001-a"}, 2), ({"who": "actor:gate"}, 4),
        ({"repo": "1", "task": "1-001-a"}, 2), ({"repo": "1", "who": "actor:gate"}, 2),
        ({"task": "2-002-b", "who": "actor:gate"}, 1), ({"repo": "2", "task": "1-001-a"}, 0),
        ({"repo": "1", "who": "name:Dana Okafor"}, 1),
        ({"repo": "1", "task": "1-001-a", "who": "actor:gate"}, 1),
        ({"repo": "1", "task": "1-001-a", "who": "name:Dana Okafor"}, 0),
    ]:  # fmt: skip
        page = show(client, **filters)
        assert count(page) == f"{number} of 10 events" and len(rows(page)) == number, filters
        options = {name: choices(page, name)[key] for name, key in filters.items()}
        assert chosen(page).items() >= options.items()
        assert UNKNOWN not in page


# AC-13


def test_repositories(client: TestClient, tmp_path: Path) -> None:
    for name in ("one/same", "two/same", "b", "a"):
        registered(client, tmp_path / name)
    remove(client, 2)
    remove(client, 4)
    page = show(client)
    here = tmp_path.resolve()
    repos = {
        "": "All repositories", "3": "b", "1": f"same · {here}/one/same", "4": "a · removed",
        "2": f"same · {here}/two/same · removed",
    }  # fmt: skip
    assert choices(page, "repo") == repos and list(choices(page, "repo")) == list(repos)
    for key, label in list(repos.items())[1:]:
        found = rows(show(client, repo=key))
        assert found and all(row[2] == f"— {label}" for row in found)


# AC-14, AC-16


def test_tasks(client: TestClient, repo: Path, tmp_path: Path) -> None:
    other = registered(client, tmp_path / "other")
    log(repo, spec(), one(0, "gate", "gate", task="002-b"), spec())
    log(other, spec())
    page = show(client)
    assert choices(page, "task") == {
        "": "All tasks", "1-001-a": "001-a · ledger-web", "1-002-b": "002-b · ledger-web",
        "2-001-a": "001-a · other",
    }  # fmt: skip
    assert [row[2] for row in rows(show(client, task="2-001-a"))] == ["001-a other"]
    page = show(client, task="1-009-z")
    assert chosen(page)["task"] == "009-z · ledger-web" and UNKNOWN not in page
    assert rows(page) == [] and NO_MATCH in page


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *(("repo", value) for value in ("9", "01", "x", "<b>s3cret", " ")),
        *(("task", value) for value in (
            "9-001-a", "01-001-a", "1", "1-", "1-Upper", "1-../x", "1-<b>s3cret", "001-a", "3-001-a",
        )),
        *(("who", value) for value in (
            "gate", "person", "actor:x", "name:x", "name:", "People", "actor:<b>s3cret", "\0",
        )),
    ],
)  # fmt: skip
def test_unrecognised_filters(
    client: TestClient, repo: Path, tmp_path: Path, name: str, value: str
) -> None:
    for number in (2, 3):
        registered(client, tmp_path / f"{number}")
    remove(client, 3)
    log(repo, spec())
    everything = show(client)
    page = show(client, **{name: value})
    assert UNKNOWN in page and UNKNOWN not in everything and "s3cret" not in page
    assert rows(page) == rows(everything) and chosen(page) == chosen(everything)
    other = ("who", "actor:spec-writer") if name != "who" else ("task", "1-001-a")
    page = show(client, **dict([(name, value), other]))
    assert UNKNOWN in page and [row[2] for row in rows(page)] == ["001-a ledger-web"]


# AC-17


def test_task_links(client: TestClient, repo: Path) -> None:
    log(repo, spec(), one(0, "spec-writer", "ci", task="002-b"))
    for before in ({}, {"repo": "1"}, {"repo": "1", "who": "actor:spec-writer", "task": "1-002-b"}):
        page = show(client, **before, **({"x": "y"} if before else {}))
        table = page.split("<tbody>")[1].split("</tbody>")[0]
        found = links(table)
        assert len(found) == len(events(page)) > 0
        for attrs, row in zip(found, events(page), strict=True):
            address = urlsplit(attrs["href"] or "")
            task = row[2].split()[0]
            assert address.path == "/audit"
            assert parse_qs(address.query) == {
                name: [value] for name, value in {**before, "task": f"1-{task}"}.items()
            }
            assert {row[2] for row in rows(show(client, attrs["href"] or ""))} == {f"{task} ledger-web"}


@pytest.mark.parametrize("bad", ["../x", "Upper", "-a", "a b", "<b>x", "javascript:x", "a\n"])
def test_invalid_task_ids_are_text(client: TestClient, repo: Path, bad: str) -> None:
    log(repo, one(0, "gate", "gate", task=bad))
    page = show(client)
    assert events(page)[0][2] == f"{bad.strip()} ledger-web"
    assert links(page.split("<tbody>")[1].split("</tbody>")[0]) == []
    assert list(choices(page, "task")) == [""]


# AC-18, AC-20, AC-21


def test_nothing_matches(client: TestClient, repo: Path) -> None:
    page = show(client, who="actor:gate")
    assert NO_MATCH in page and NO_MATCH_READ not in page
    assert NO_MATCH not in show(client)
    write(repo, EVENTS, "x\n")
    page = show(client, who="actor:gate")
    assert NO_MATCH_READ in page and NO_MATCH not in page


def test_a_repo_that_cannot_be_read(client: TestClient, tmp_path: Path) -> None:
    repos = [registered(client, tmp_path / name) for name in ("one/same", "two/same", "fine", "none")]
    log(repos[2], spec())
    write(repos[1], EVENTS, "").unlink()
    (repos[1] / EVENTS).symlink_to("/etc/hosts")
    repos[0].rename(tmp_path / "gone")
    for filters in ({}, {"repo": "3"}, {"who": "actor:gate"}):
        page = show(client, **filters)
        [part] = re.findall(r'<section class="card unread".*?</section>', page, re.DOTALL)
        assert text(f"</header>{part}") == (
            f"Could not be read same · {repos[0]} repository folder {WHY['gone']} "
            f"same · {repos[1]} {EVENTS} {WHY['link']}"
        )
        assert (NO_MATCH_READ in page) == ("who" in filters)
    assert len(events(show(client))) == 1
    for number in (1, 2):
        remove(client, number)
    assert "Could not be read" not in show(client)


def test_lines_that_are_not_used(
    client: TestClient, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = registered(client, tmp_path / "other")
    assert "event log" not in show(client)
    write(repo, EVENTS, b"\n".join([b"x", b"x", raw(version=2), b"{}", GOOD, b'{"s3cret']))
    write(other, EVENTS, b"x\n" + GOOD)
    used = (
        "ledger-web : lines of the event log that could not be used: 2 broken, "
        "1 of an unsupported version, 1 unexpected, 1 half-written at the end."
    )
    for filters in ({}, {"repo": "2"}):
        page = show(client, **filters)
        shown = text(f"</header>{page}")
        assert used in shown and "s3cret" not in page and "Older lines" not in page
        assert "other : lines of the event log that could not be used: 1 broken." in shown
    monkeypatch.setattr(reader, "LINES", 1)
    shown = text(f"</header>{show(client)}")
    assert "other : older lines of the event log that were not read: 1." in shown
    assert "1 broken" not in shown


# AC-19


def test_first_run(client: TestClient, tmp_path: Path) -> None:
    page = show(client)
    assert "<h1>Audit history</h1>" in page and PANEL in page
    assert not re.search(r"<(form|table|select)\b|newest first", page)
    registered(client, tmp_path / "one")
    assert PANEL not in show(client)
    remove(client, 1)
    page = show(client)
    assert PANEL not in page and count(page) == "2 of 2 events"


# AC-22, AC-23


def test_history_links(client: TestClient, repo: Path, tmp_path: Path) -> None:
    other = registered(client, tmp_path / "other")
    for folder in (repo, other):
        save(folder, state="needs_human")
        log(folder, spec())

    def history(path: str) -> list[dict[str, str | None]]:
        page = client.get(path).text
        ids = re.findall(r'\sid="([^"]+)"', page)
        assert len(ids) == len(set(ids))
        return [one for one in links(page) if (one["href"] or "").startswith("/audit?")]

    for content in (None, "", "# Title"):  # missing, refused, shown
        if content is not None:
            write(repo, ".factory/001-a/spec.md", content)
        for path in (TASK, f"{TASK}/spec"):
            assert history(path) == [{"id": "to-history", "href": "/audit?task=1-001-a"}]
    for _ in range(2):
        found = history("/inbox")
        assert {one["id"]: one["href"] for one in found} == {
            f"history-{number}-001-a": f"/audit?task={number}-001-a" for number in (1, 2)
        }
        assert {one["aria-label"] for one in found} == {
            "History: 001-a, ledger-web", "History: 001-a, other",
        }  # fmt: skip
    assert history("/") == []
    page = show(client, found[0]["href"] or "")
    assert len(rows(page)) == 1 and chosen(page)["task"].startswith("001-a · ")


# AC-24, AC-26


def test_what_is_read(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, spec="# Title")
    log(repo, spec())
    write(repo, CONFIG, "{}")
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
    with monkeypatch.context() as patched:
        patched.setattr(os, "open", recorded)
        audit.audit([web.Repo(1, "ledger-web", str(repo))], [], {})
        assert opened[-2:] == [".factory", "events.jsonl"]
        assert set(opened) == {"/", ".", *repo.parts[1:], ".factory", "events.jsonl"}
        threads.clear()
        show(client)
    assert threads and client.get("/loop").json() not in threads


def test_the_call_that_reads_a_log(repo: Path) -> None:
    path = str(repo)
    assert reader.all_events(path) == "missing"
    assert reader.all_events(f"{path}/none") == Problem(".", "gone")
    write(repo, EVENTS, b"\n".join([GOOD, raw(task="002-b"), b"x\n"]))
    both = [EVENT, EVENT._replace(task="002-b")]
    assert reader.all_events(path) == EventLog(both, 1, 0, 0, False)


def test_the_page_is_not_replaced(client: TestClient, repo: Path) -> None:
    page = client.get("/audit").text
    assert "htmx" not in page and '<script src="/static/live.js" type="module"></script>' in page
    # The script replaces these, and disables the buttons of this form.
    assert not re.search(r'id="(board|inbox|task|spec)"|repo-form', page)


# AC-25


def test_text_is_escaped(
    client: TestClient, tmp_path: Path, data_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    nasty = "<script>alert(1)</script>\"&'"
    name = "<img src=x>\"&'"
    repos = [registered(client, tmp_path / part / name) for part in ("one", "two")]
    rename(data_folder, nasty)
    event = {**one("s3cret" + nasty, "gate", "gate", nasty, nasty, task=nasty), "model": nasty}
    log(repos[0], event, spec())
    repos[1].rename(tmp_path / "gone")
    for filters in ({}, {"who": f"name:{nasty}"}, {"who": "actor:spec-writer"}):
        page = show(client, **filters)
        assert "<script" not in page and "<img" not in page and "alert(1)</" not in page
        assert str(escape(nasty)) in page and str(escape(name)) in page
        for attrs in links(page):
            assert re.fullmatch(r"/audit(/export)?(\?[A-Za-z0-9=&%+_.-]+)?", attrs["href"] or "")
        assert not re.search(r"\sstyle=|\son\w+=", page)
    assert [row[3] for row in rows(show(client, who=f"name:{nasty}"))] == [f"{nasty} person"]
    assert "s3cret" not in caplog.text
    assert b"s3cret" not in (data_folder / "crewboard.db").read_bytes()


def test_the_page_only_reads(client: TestClient, repo: Path) -> None:
    data = {"csrf": csrf(client, "/")}
    assert client.post("/audit", data=data).status_code == 405


def test_many_events(repo: Path) -> None:
    lines = [json.dumps(one(number, "gate", "gate")) for number in range(20_000)]
    write(repo, EVENTS, "\n".join(lines))
    found = audit.audit([web.Repo(1, "x", str(repo))], [], {})
    assert (found.total, len(found.rows)) == (20_000, 500)
    assert moment(at(19_999)) and found.rows[0].time == local(at(19_999))


# AC-27: a person checks the layout


def test_the_table_scrolls_in_its_card(client: TestClient, repo: Path) -> None:
    page = show(client)
    assert '<section class="card history" role="region" aria-label="Events" tabindex="0">' in page
    assert OURS[".history"]["overflow-x"] == "auto"
    assert OURS[".history td"]["overflow-wrap"] == "anywhere"
    assert OURS[".history .chip"]["white-space"] == "normal"
