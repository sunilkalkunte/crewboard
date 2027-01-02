"""The CSV export of Audit: its control, records, file and safety. The numbers are those of the F14 spec.

The layout, the download in a browser and the file in a spreadsheet were left to a person.
"""

import csv
import io
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.access import CSP
from tests.test_access import csrf, new_client, sign_in
from tests.test_audit import NO_MATCH, UNKNOWN, date, rename, rows, show
from tests.test_board import registered, save
from tests.test_reader import GOOD
from tests.test_repos import add, remove
from tests.test_setup import CONFIG, EVENTS, write
from tests.test_shell import Outline
from tests.test_task import BAD_TIMES, at, built, log, merge, one, spec, verdict

EXPORT = "/audit/export"
HEADER = "time,event,task,repo,who,who_type,model,commit,result"
EMPTY = f"\ufeff{HEADER}\r\n".encode()
REFUSED = (
    "Nothing was exported, because a filter was not recognised. "
    "Open Audit and choose the filters again."
)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "code/ledger-web")


@pytest.fixture
def india(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with monkeypatch.context() as patched:
        patched.setenv("TZ", "Asia/Kolkata")
        time.tzset()
        yield
    time.tzset()


def download(client: TestClient, address: str = EXPORT, **filters: str) -> bytes:
    response = client.get(address, params=filters or None)
    assert response.status_code == 200
    return response.content


def parsed(data: bytes) -> list[dict[str, str]]:
    found = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))
    assert all(None not in row and None not in row.values() for row in found)
    return found


def exported(client: TestClient, address: str = EXPORT, **filters: str) -> list[dict[str, str]]:
    return parsed(download(client, address, **filters))


def own(found: list[dict[str, str]]) -> list[dict[str, str]]:
    """The rows of events, without those of Crewboard's actions."""
    return [row for row in found if row["who_type"] != "person"]


def control(page: str) -> dict[str, str | None]:
    [form] = re.findall(r"<form.*?</form>", page, re.DOTALL)
    clear, export = [(attrs, shown) for tag, attrs, shown in Outline(form).found if tag == "a"]
    assert (clear[1], export[1]) == ("Clear filters", "Export CSV")
    return export[0]


# AC-1, AC-2


def test_the_control(client: TestClient, repo: Path) -> None:
    assert control(show(client)) == {"class": "btn primary", "href": EXPORT}
    page = show(client, who="actor:gate")
    assert NO_MATCH in page and control(page)["href"] == f"{EXPORT}?who=actor%3Agate"


def test_first_run_has_no_control(client: TestClient) -> None:
    assert "Export" not in show(client)


def test_the_control_carries_the_applied_filters(
    client: TestClient, repo: Path, data_folder: Path
) -> None:
    name = "Zoë & Co=+#?%\"'<b>/ x"
    rename(data_folder, name)
    log(repo, spec(), one(0, "gate", "gate", task="002-b"))
    for filters, number in [
        ({"who": f"name:{name}"}, 1), ({"repo": "1"}, 3), ({"task": "1-002-b"}, 1),
        ({"repo": "1", "task": "1-001-a", "who": "actor:spec-writer"}, 1),
    ]:  # fmt: skip
        page = show(client, **filters)
        found = exported(client, control(page)["href"] or "")
        assert len(found) == len(rows(page)) == number
    page = show(client, repo="1", task="9-s3cret", who="actor:gate", x="y")
    assert UNKNOWN in page
    assert control(page)["href"] == f"{EXPORT}?repo=1&who=actor%3Agate"


# AC-3, AC-4


def test_the_response(client: TestClient, repo: Path) -> None:
    headers = client.get(EXPORT).headers
    assert headers["content-type"] == "text/csv; charset=utf-8"
    assert headers["content-disposition"] == 'attachment; filename="crewboard-audit.csv"'
    assert headers["cache-control"] == "no-store"
    for name, value in client.get("/audit").headers.items():
        if name not in ("content-type", "content-length", "date"):
            assert headers[name] == value
    assert headers["content-security-policy"] == CSP


def test_a_session_is_needed(client: TestClient, repo: Path) -> None:
    client.cookies.clear()
    response = client.get(EXPORT)
    assert (response.status_code, response.headers["location"]) == (303, "/sign-in")
    assert response.content == b""


# AC-5


def test_every_match_is_exported(client: TestClient, repo: Path) -> None:
    log(repo, one(0, "gate", "gate", "old", task="002-b"),
        *(one(number, "checks", "ci", str(number)) for number in range(1, 701)))  # fmt: skip
    found = exported(client)
    assert len(found) == 702
    assert [row["result"] for row in own(found)] == [*map(str, range(700, 0, -1)), "old"]
    assert len(exported(client, task="1-001-a")) == 700
    assert [row["result"] for row in exported(client, task="1-002-b")] == ["old"]


def test_the_records_are_those_of_the_page(client: TestClient, repo: Path, tmp_path: Path) -> None:
    other = registered(client, tmp_path / "other/ledger-web")
    gone = registered(client, tmp_path / "gone")
    log(gone, spec())
    remove(client, 3)
    log(repo, built(0), verdict(20, "code", "pass", "a"), verdict(9, "code", "pass", "a"),
        merge(30, "person"), one("x", "person", "approval"))  # fmt: skip
    log(other, verdict(20, "code", "pass", "a"), one("2026-01-01T12:00:00+01:00", "ux", "ci"))
    for filters in ({}, {"repo": "1"}, {"repo": "3"}, {"who": "actor:person"},
                    {"who": "name:Dana Okafor"}, {"task": "2-001-a"}):  # fmt: skip
        found = exported(client, **filters)
        shown = rows(show(client, **filters))
        assert found and [
            [f"{row['task'] or '—'} {row['repo']}", f"{row['who']} {row['who_type']}",
             row["commit"] or "—", row["result"] or "—"] for row in found
        ] == [[row[2], row[3], row[5], row[6]] for row in shown]  # fmt: skip
    assert len([row for row in exported(client) if row["event"] == "Verdict"]) == 2
    log(repo, spec())  # after the page was opened
    assert [row["event"] for row in exported(client, task="1-001-a")] == ["Spec file changed"]


# AC-6, AC-7


def test_only_the_header(client: TestClient, tmp_path: Path) -> None:
    assert download(client) == EMPTY
    registered(client, tmp_path / "one")
    assert download(client, who="actor:gate") == EMPTY
    assert download(client, task="1-009-z") == EMPTY


@pytest.mark.parametrize(
    "filters",
    [
        {"repo": "9"}, {"who": "name:<b>s3cret"}, {"task": "1-../s3cret"}, {"task": "2-001-a"},
        {"repo": "1", "who": "s3cret"}, {"repo": "s3cret", "task": "1-001-a"},
    ],
)  # fmt: skip
def test_an_unrecognised_filter_is_refused(
    client: TestClient, repo: Path, tmp_path: Path, filters: dict[str, str]
) -> None:
    log(repo, spec())
    log(registered(client, tmp_path / "other"), spec())
    remove(client, 2)
    assert UNKNOWN in show(client, **filters)
    response = client.get(EXPORT, params=filters)
    assert (response.status_code, response.text) == (400, REFUSED)
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert "content-disposition" not in response.headers


def test_what_the_page_ignores_is_ignored(client: TestClient, repo: Path) -> None:
    assert download(client, f"{EXPORT}?repo=&task=&who=&x=y") == download(client)


# AC-8


def test_what_cannot_be_read_is_left_out(client: TestClient, repo: Path, tmp_path: Path) -> None:
    registered(client, tmp_path / "other").rename(tmp_path / "gone")
    write(repo, EVENTS, b"\n".join([b"x", b"{}", GOOD, b'{"s3cret']))
    assert len(own(exported(client))) == 1 and len(exported(client)) == 3
    page = show(client)
    assert "Could not be read" in page and "could not be used" in page


# AC-9, AC-10


def test_the_exact_file(client: TestClient, repo: Path, data_folder: Path, india: None) -> None:
    date(data_folder, "2026-01-01T09:00:00+00:00")
    commit = "0123456789abcdef0123456789abcdef01234567"
    log(repo, {**one("2026-01-01T10:00:00.25Z", "code", "verdict", "pass", commit), "model": "strong"})
    assert download(client).decode() == (
        f"\ufeff{HEADER}\r\n"
        '"2026-01-01T15:30:00.250000+05:30","Verdict","001-a","ledger-web","Code","agent",'
        f'"strong","{commit}","pass"\r\n'
        '"2026-01-01T14:30:00+05:30","Added repository","","ledger-web","Dana Okafor","person",'
        '"","","Done"\r\n'
    )


@pytest.mark.parametrize("bad", BAD_TIMES)
def test_an_unusable_time_is_the_recorded_text(client: TestClient, repo: Path, bad: str) -> None:
    log(repo, spec(bad))
    assert exported(client)[-1]["time"] == bad


def test_a_time_names_the_same_moment(client: TestClient, repo: Path) -> None:
    log(repo, spec("2026-07-01T10:00:00-05:00"))
    [found] = own(exported(client))
    when = datetime.fromisoformat(found["time"])
    assert when.tzinfo and when == datetime.fromisoformat("2026-07-01T10:00:00-05:00")


# AC-11, AC-12


def test_the_text_of_the_page(client: TestClient, repo: Path) -> None:
    log(repo, merge(3, "person"), merge(2), merge(1, "person", "not merged"),
        one(0, "session", "spec_written"))  # fmt: skip
    found = own(exported(client))
    assert [(row["event"], row["who"], row["who_type"]) for row in found] == [
        ("Merge (time is when swfactory noticed it) (merge time: Data missing)", "person", "terminal"),
        ("Merge (merge time: Data missing)", "Publish", "system"), ("Merge", "person", "terminal"),
        ("Spec file changed (by session)", "Session", "system"),
    ]  # fmt: skip
    remove(client, 1)
    add(client, repo)
    labels = {row["repo"] for row in exported(client, repo="1")}
    assert len(labels) == 1 and " · removed 2" in labels.pop()


def test_absent_and_invalid_values(client: TestClient, repo: Path) -> None:
    for absent in (None, ""):
        log(repo, {**one(0, "gate", "gate", "", absent, task="Not valid"), "model": absent})
        [found] = own(exported(client))
        assert found["task"] == "Not valid"
        assert (found["model"], found["commit"], found["result"]) == ("", "", "")
        assert "—" not in download(client).decode()


# AC-13, AC-14


@pytest.mark.parametrize(
    "value",
    ['a,b', 'a"b""', '"', "a\r\nb", "a\rb", "a\nb", "a\tb", "a=b", "a\0b", "é 漢字 🙂", "\u2028",
     "\ufeffx", " =1", "'=1", "—", "x" * 100_000],
)  # fmt: skip
def test_values_are_read_back(client: TestClient, repo: Path, value: str) -> None:
    log(repo, {**one(value, "gate", "gate", value, value, task=value), "model": value})
    [found] = own(exported(client))
    assert {found[name] for name in ("time", "task", "model", "commit", "result")} == {value}


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r", "\n"])
def test_formulas_are_neutralised(
    client: TestClient, tmp_path: Path, data_folder: Path, start: str
) -> None:
    value = f'{start}1+"2",3'
    repo = registered(client, tmp_path / value)
    rename(data_folder, value)
    log(repo, {**one(value, "gate", "gate", value, value, task=value), "model": value})
    action, event = exported(client)
    safe = f"'{value}"
    assert (action["repo"], action["who"]) == (safe, safe)
    names = ("time", "task", "repo", "model", "commit", "result")
    assert {event[name] for name in names} == {safe}
    assert download(client).count(f"\"'{start}1".encode()) == 8


# AC-15, AC-16


def test_what_is_read(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, spec="# Title")
    log(repo, spec())
    write(repo, CONFIG, "{}")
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
        download(client)
    assert set(opened) == {"/", ".", *repo.parts[1:], ".factory", "events.jsonl"}
    assert client.get("/loop").json() not in threads


def test_nothing_is_recorded(
    client: TestClient, repo: Path, data_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    log(repo, one("s3cret", "gate", "gate", "s3cret", "s3cret", task="s3cret"))

    def state() -> tuple[list[str], dict[str, bytes]]:
        db = sqlite3.connect(data_folder / "crewboard.db")
        dump = list(db.iterdump())
        db.close()
        files = [one for folder in (data_folder, repo) for one in folder.rglob("*") if one.is_file()]
        return dump, {str(file): file.read_bytes() for file in files}

    before = state()
    assert b"s3cret" in download(client)
    assert state() == before
    assert "s3cret" not in caplog.text
    assert client.post(EXPORT, data={"csrf": csrf(client, "/")}).status_code == 405


def test_the_page_keeps_its_limit(client: TestClient, repo: Path) -> None:
    log(repo, *(one(at(number), "checks", "ci") for number in range(600)))
    assert len(rows(show(client))) == 500 and len(exported(client)) == 601
