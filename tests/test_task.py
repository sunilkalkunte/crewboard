"""Task detail: its header, stages, activity and data notes. The numbers are those of the F08 spec.

What happens only in the browser was checked in a browser.
"""

import html
import json
import os
import re
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import detail, reader
from app.reader import EventLog, Problem
from app.store import Repo
from app.views import STATES, WHY
from tests.test_access import new_client, sign_in
from tests.test_board import SPEC, ago, registered, save
from tests.test_reader import EVENT, GOOD
from tests.test_reader import line as raw
from tests.test_repos import text
from tests.test_setup import EVENTS, MIB, STATUS, not_root, write
from tests.test_shell import OURS

PAGE = "/repos/1/tasks/001-a"
NONE = "No events are recorded for this task."
UNKNOWN = "time in this stage unknown"
WAITING, NOW, NEXT, LATER = "Waiting on you", "Now", "Next", "Later"
DONE, FAILED, UNRECORDED = "Done", "Checks failed", "Not recorded"
Stages = list[tuple[str, str, str]]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "ledger-web")


def at(seconds: float) -> str:
    return (datetime.fromisoformat("2026-01-01T10:00:00+00:00") + timedelta(seconds=seconds)).isoformat()


def one(when: float | str, actor: str, action: str, result: str = "", commit: str | None = None,
        task: str = "001-a") -> dict[str, Any]:  # fmt: skip
    time = when if isinstance(when, str) else at(when)
    return {"version": 1, "time": time, "task": task, "actor": actor, "model": None,
            "commit": commit, "action": action, "result": result}  # fmt: skip


def spec(when: float | str = 0) -> dict[str, Any]:
    return one(when, "spec-writer", "spec_written")


def approval(when: float | str = 60) -> dict[str, Any]:
    return one(when, "person", "approval", "recorded")


def built(when: float | str = 100) -> dict[str, Any]:
    return one(when, "checks", "build_started", commit="base")


def checks(when: float, commit: str, result: str | None = "passed") -> list[dict[str, Any]]:
    """Started, and finished 10 seconds later unless the result is None."""
    started = one(when, "checks", "checks_started", commit=commit)
    finished = one(when + 10, "checks", "checks_finished", result or "", commit)
    return [started, finished] if result else [started]


def verdict(when: float, actor: str, result: str, commit: str) -> dict[str, Any]:
    return one(when, actor, "verdict", result, commit)


def gate(when: float | str, result: str = "would merge") -> dict[str, Any]:
    return one(when, "gate", "gate", result, "b")


def merge(when: float | str, actor: str = "publish", result: str = "merged") -> dict[str, Any]:
    return one(when, actor, "merge", result, "b")


TWO_ROUNDS = [
    spec(), approval(), built(),
    *checks(350, "a"), verdict(380, "code", "changes", "a"),
    *checks(545, "b"), verdict(600, "code", "pass", "b"), verdict(640, "approver", "pass", "b"),
    gate(650),
]  # fmt: skip


def log(repo: Path, *events: dict[str, Any]) -> None:
    write(repo, EVENTS, "".join(json.dumps(event) + "\n" for event in events))


def page(client: TestClient) -> str:
    response = client.get(PAGE)
    assert response.status_code == 200
    return response.text.split("</header>")[1]


def show(client: TestClient, repo: Path, state: str, *events: dict[str, Any]) -> str:
    save(repo, state=state)
    log(repo, *events)
    return page(client)


def stages(page: str) -> Stages:
    [found] = re.findall(r'<ol class="stages"[^>]* aria-label="Stages">(.*?)</ol>', page, re.DOTALL)
    items = re.findall(
        r'<li class="card">\s*<span class="chip (\w+)">([^<]+)</span>\s*'
        r"<strong>([^<]+)</strong>\s*(?:<span>([^<]*)</span>\s*)?</li>",
        found,
    )
    assert len(items) == found.count("<li")
    kinds = {NOW: "work", WAITING: "need", DONE: "ok", FAILED: "bad"}
    assert all(kind == kinds.get(word, "idle") for kind, word, *_ in items)
    return [(name, word, html.unescape(note)) for _, word, name, note in items]


def words(page: str) -> list[tuple[str, str]]:
    return [(name, word) for name, word, _ in stages(page)]


def notes(page: str) -> dict[str, str]:
    return {name: note for name, _, note in stages(page) if note}


def activity(page: str) -> dict[str, list[tuple[str, str]]]:
    """The entries of each column as (time, the rest)."""
    found = {}
    for part in re.findall(r"<section>(.*?)</section>", page, re.DOTALL):
        [name] = re.findall(r"<h3>.*?</span>(.*?)</h3>", part, re.DOTALL)
        found[name] = [
            (when, text(f"</header>{rest}"))
            for when, rest in re.findall(r'<li><span class="mono">(.*?)</span>(.*?)</li>', part, re.DOTALL)
        ]
    return found


def local(when: str) -> str:
    return datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M:%S")


# AC-1


def test_the_header(client: TestClient, repo: Path) -> None:
    save(repo, spec="# Add export", state="reviewing")
    log(repo, one(ago(minutes=6), "checks", "checks_started", commit="a"))
    found = page(client)
    assert '<a id="to-board" href="/">Board</a>' in found
    shown = text(f"</header>{found}")
    assert "Board / 001-a · ledger-web · branch factory/001-a · History Add export In review" in shown
    assert "In review low risk · round 2 of 3 · 6m in this stage" in shown
    assert '<h1 class="task-title">Add export</h1>' in found


@pytest.mark.parametrize("branch", [None, ""])
def test_no_branch_no_title(client: TestClient, repo: Path, branch: str | None) -> None:
    save(repo, branch=branch, risk=None, round=0)
    found = page(client)
    assert "branch" not in found
    assert '<h1 class="task-title">001-a</h1>' in found
    assert "risk not recorded · no round checked yet" in text(f"</header>{found}")


@pytest.mark.parametrize("state", STATES)
def test_the_state_chip_is_that_of_the_board(client: TestClient, repo: Path, state: str) -> None:
    save(repo, state=state, risk="high")
    _, label, kind = STATES[state]
    found = page(client)
    head = found.split('class="task-head"')[1].split("</div>")[0]
    assert f'<span class="chip {kind}">{label}</span>' in head and "high risk" in head


# AC-2


def test_time_in_stage(client: TestClient, repo: Path) -> None:
    old, new = ago(hours=5), ago(hours=2)
    start = {**checks(0, "b")[0], "time": new}
    cases: list[tuple[str, list[dict[str, Any]]]] = [
        ("awaiting_approval", [spec(new), spec(ago(minutes=5)), approval(ago(minutes=4))]),
        ("building", [built(old), built(new)]),
        ("checking", [{**checks(0, "a")[0], "time": old}, start, {**start, "time": ago(minutes=1)}]),
        ("reviewing", [start, {**checks(0, "b")[1], "time": ago(minutes=9)}]),
        ("checks_failed", [start]),
        *((state, [gate(old), gate(new), merge(ago(minutes=1), result="not merged")])
          for state in ("waiting_for_ci", "would_merge", "needs_human")),
    ]  # fmt: skip
    for state, events in cases:
        assert " · 2h in this stage" in show(client, repo, state, *events), state
        found = show(client, repo, state)
        assert UNKNOWN in found and "in this stage" in found, state
    for state in ("approved", "merged"):
        assert "in this stage" not in show(client, repo, state, *TWO_ROUNDS)
        assert "this stage" not in show(client, repo, state)
    assert "this stage" not in show(client, repo, "reviewing", *TWO_ROUNDS)


BAD_TIMES = [
    "", "s3cret", "2026-01-01", "2026-01-01T10:00:00", "2026-01-01 10:00:00Z", "T",
    "0001-01-01T00:00:00+23:59", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59-23:59", "9" * 5000,
]  # fmt: skip


# AC-10


@pytest.mark.parametrize("bad", BAD_TIMES)
def test_unusable_times(client: TestClient, repo: Path, bad: str) -> None:
    assert UNKNOWN in show(client, repo, "building", built(bad))
    assert activity(page(client)) == {"Checks": [(bad, "Build started")]}
    starts = {"spec_written", "build_started", "checks_started", "gate"}
    for wrong in (starts, set(detail.LABELS) - starts):
        events = [
            {**event, "time": bad} if event["action"] in wrong else event
            for event in [*TWO_ROUNDS, merge(700)]
        ]
        found = notes(show(client, repo, "merged", *events))
        # A build starts and ends with an event of the first kind.
        assert found.pop("Build", None) == (None if wrong == starts else "4m 10s")
        assert not re.search(r"\d", " ".join(found.values()))


def test_a_stage_that_starts_in_the_future(client: TestClient, repo: Path) -> None:
    assert UNKNOWN in show(client, repo, "building", built(ago(minutes=-5)))


def test_times_at_the_edge_that_are_usable(client: TestClient, repo: Path) -> None:
    for year in ("0002", "9998"):
        show(client, repo, "building", built(f"{year}-01-01T00:00:00Z"))


def test_negative_durations(client: TestClient, repo: Path) -> None:
    events = [spec(500), approval(400), built(300), *checks(200, "a", None),
              verdict(100, "code", "pass", "a"), *checks(50, "b"), gate(40), merge(30)]  # fmt: skip
    found = notes(show(client, repo, "merged", *events))
    assert found == {"Spec": "Approved by a person", "Review 2": "10s", "Merge": "Merged by swfactory"}


# AC-3, AC-7


def test_rounds(client: TestClient, repo: Path) -> None:
    names = ["Spec", "Build", "Review 1", "Approver", "Merge"]
    two = [*names[:3], "Fix", "Review 2", *names[3:]]
    a, b = checks(200, "a"), checks(300, "b")
    old = checks(10, "z")
    for events, expected in [
        ([], names),
        (a, names),
        ([*a, *a], names),
        ([*a, *b, *a], two),
        ([*a, gate(250), *b, gate(400)], two),
        ([*old, built(), *a], names),
        ([*old, built()], names),
        ([*old, *a], two),
        ([*a, *b, *checks(400, "c")], [*two[:5], "Fix", "Review 3", *names[3:]]),
    ]:
        found = show(client, repo, "reviewing", *events)
        assert [name for name, *_ in stages(found)] == expected
        assert "round 2 of 3" in found


def test_the_latest_of_two_equal_build_events(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "building", built(), *checks(200, "a"), built())
    assert words(found)[1:3] == [("Build", NOW), ("Review 1", NEXT)] and "Build" not in notes(found)


def test_the_gate_does_not_end_build(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "reviewing", built(), gate(150), *checks(200, "a"))
    assert notes(found)["Build"] == "1m 40s"


# AC-4, AC-5, AC-6


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("awaiting_approval", [WAITING, NEXT, LATER, LATER, LATER]),
        ("approved", [UNRECORDED, NEXT, LATER, LATER, LATER]),
        ("building", [UNRECORDED, NOW, NEXT, LATER, LATER]),
        ("checking", [UNRECORDED, UNRECORDED, NOW, NEXT, LATER]),
        ("reviewing", [UNRECORDED, UNRECORDED, NOW, NEXT, LATER]),
        ("checks_failed", [UNRECORDED, UNRECORDED, FAILED, NEXT, LATER]),
        ("waiting_for_ci", [UNRECORDED] * 4 + [NOW]),
        ("would_merge", [UNRECORDED] * 4 + [WAITING]),
        ("needs_human", [UNRECORDED] * 4 + [WAITING]),
        ("merged", [UNRECORDED] * 4 + [DONE]),
    ],
)
def test_stages_from_the_state_alone(
    client: TestClient, repo: Path, state: str, expected: list[str]
) -> None:
    for other in (False, True):
        save(repo, state=state)
        if other:
            log(repo, *({**event, "task": "002-b"} for event in TWO_ROUNDS))
        found = page(client)
        names = ["Spec", "Build", "Review 1", "Approver", "Merge"]
        assert words(found) == list(zip(names, expected, strict=True))
        assert notes(found) == ({"Merge": "Waiting for CI"} if state == "waiting_for_ci" else {})
        assert NONE in found and "The builder records no events of its own." in found
        assert activity(found) == {}


def test_every_state_has_a_stage() -> None:
    assert set(detail.CURRENT) == set(STATES)


ROUND_NAMES = ["Spec", "Build", "Review 1", "Fix", "Review 2", "Approver", "Merge"]


@pytest.mark.parametrize(
    ("state", "count", "expected"),
    [
        ("checking", 6, [DONE, DONE, DONE, DONE, NOW, NEXT, LATER]),
        ("reviewing", 7, [DONE, DONE, DONE, DONE, NOW, NEXT, LATER]),
        ("reviewing", 8, [DONE, DONE, DONE, DONE, DONE, DONE, NEXT]),
        ("waiting_for_ci", 9, [DONE] * 6 + [NOW]),
        ("would_merge", 9, [DONE] * 6 + [WAITING]),
        ("merged", 9, [DONE] * 7),
    ],
)
def test_two_rounds(
    client: TestClient, repo: Path, state: str, count: int, expected: list[str]
) -> None:
    events = [event for event in TWO_ROUNDS if event["actor"] != "code"]
    found = show(client, repo, state, *events[:count])
    assert words(found) == list(zip(ROUND_NAMES, expected, strict=True))


def test_an_approver_verdict_of_an_older_round(client: TestClient, repo: Path) -> None:
    events = [built(), *checks(200, "a"), verdict(230, "approver", "escalate", "a"), *checks(300, "b")]
    found = show(client, repo, "reviewing", *events)
    assert words(found)[-3:] == [("Review 2", NOW), ("Approver", NEXT), ("Merge", LATER)]
    found = show(client, repo, "needs_human", *events, gate(400))
    assert stages(found)[-2:] == [("Approver", UNRECORDED, ""), ("Merge", WAITING, "")]


def test_failed_checks(client: TestClient, repo: Path) -> None:
    events = [built(), *checks(200, "a", "failed")]
    found = show(client, repo, "needs_human", *events, gate(300))
    assert words(found)[2:] == [("Review 1", FAILED), ("Approver", UNRECORDED), ("Merge", WAITING)]
    found = show(client, repo, "reviewing", *events, *checks(300, "b"))
    assert words(found)[2:5] == [("Review 1", FAILED), ("Fix", DONE), ("Review 2", NOW)]
    found = show(client, repo, "checks_failed", *events)
    assert stages(found)[2] == ("Review 1", FAILED, "")
    # The latest result of a round counts.
    found = show(client, repo, "needs_human", *events, *checks(300, "a"))
    assert words(found)[2] == ("Review 1", DONE)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("awaiting_approval", [WAITING, NEXT, LATER, LATER, LATER, LATER, LATER]),
        ("approved", [DONE, NEXT, LATER, LATER, LATER, LATER, LATER]),
        ("building", [DONE, NOW, NEXT, LATER, LATER, LATER, LATER]),
    ],
)
def test_rounds_of_an_earlier_build(
    client: TestClient, repo: Path, state: str, expected: list[str]
) -> None:
    events = [spec(), built(), *checks(200, "a", "failed"), *checks(300, "b"),
              verdict(320, "approver", "pass", "b"), gate(330), merge(340)]  # fmt: skip
    found = show(client, repo, state, *events)
    assert words(found) == list(zip(ROUND_NAMES, expected, strict=True))
    assert notes(found) == {}


def test_an_approval_does_not_end_a_spec_that_waits(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "awaiting_approval", spec(), approval(), spec(70))
    assert stages(found)[0] == ("Spec", WAITING, "")


# AC-8, AC-9


def test_durations(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "merged", *TWO_ROUNDS, merge(650 + 3600 + 720))
    assert notes(found) == {
        "Spec": "Approved by a person · 1m",
        "Build": "4m 10s",
        "Review 1": "30s",
        "Fix": "2m 45s",
        "Review 2": "55s",
        "Approver": "pass",
        "Merge": "Merged by swfactory · 1h 12m",
    }
    found = show(client, repo, "reviewing", *TWO_ROUNDS[:-2])
    assert "Review 2" not in notes(found) and "Merge" not in notes(found)


def test_a_fix_after_an_interrupted_check(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "reviewing", built(), *checks(200, "a", None), *checks(300, "b"))
    assert stages(found)[2:4] == [("Review 1", DONE, ""), ("Fix", DONE, "")]


def test_a_repeated_check_is_not_the_end_of_a_fix(client: TestClient, repo: Path) -> None:
    events = [built(), *checks(200, "a"), *checks(230, "a"), *checks(300, "b")]
    found = notes(show(client, repo, "reviewing", *events))
    assert (found["Review 1"], found["Fix"]) == ("40s", "1m")


def test_the_latest_approver_verdict(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "needs_human", *TWO_ROUNDS, verdict(700, "approver", "escalate", "b"))
    assert notes(found)["Approver"] == "escalate"


def test_the_merge_note(client: TestClient, repo: Path) -> None:
    by_hand, failed = merge(900, "person"), merge(700, result="not merged")
    for state, events, expected in [
        ("merged", [by_hand], "Merged by hand"),
        ("merged", [failed, by_hand], "Merged by hand"),
        ("merged", [failed], None),
        ("merged", [], None),
        ("would_merge", [failed], "Not merged automatically"),
        ("needs_human", [failed], "Not merged automatically"),
        ("would_merge", [], None),
        ("waiting_for_ci", [], "Waiting for CI"),
        ("checking", [failed], None),
    ]:
        found = show(client, repo, state, *TWO_ROUNDS, *events)
        assert notes(found).get("Merge") == expected, state


# AC-11, AC-12, AC-13, AC-14


def test_columns_and_their_order(client: TestClient, repo: Path) -> None:
    actors = ["publish", "gate", "checks", "approver", "ux", "code", "security", "spec-writer",
              "session", "person"]  # fmt: skip
    events = [one(number, actor, "ci", f"r{number}") for number, actor in enumerate(actors)]
    other = one(3, "gate", "gate", "s3cret", task="002-b")
    found = show(client, repo, "merged", *events, other)
    assert list(activity(found)) == [
        "Person", "Session", "Spec writer", "Security", "Code", "UX", "Approver", "Checks", "Gate",
        "Publish",
    ]  # fmt: skip
    assert "s3cret" not in found and NONE not in found
    show(client, repo, "merged", gate(5, "b"), gate(4, "a"), gate(5, "b"))
    assert activity(page(client)) == {
        "Gate": [(local(at(5)), "Gate b"), (local(at(4)), "Gate a"), (local(at(5)), "Gate b")]
    }


def test_labels(client: TestClient, repo: Path) -> None:
    labels = {
        "spec_written": "Spec file changed", "approval": "Approval",
        "build_started": "Build started", "checks_started": "Checks started",
        "checks_finished": "Checks finished", "verdict": "Verdict", "gate": "Gate",
        "pull_request": "Pull request", "ci": "CI", "merge": "Merge",
        "outcome": "Outcome",
    }  # fmt: skip
    assert all(map(reader.EVENT["action"], labels))
    events = [one(number, "session", action) for number, action in enumerate(labels)]
    found = activity(show(client, repo, "merged", *events))
    assert [shown for _, shown in found["Session"]] == list(labels.values())


def test_a_hand_merge_entry(client: TestClient, repo: Path) -> None:
    noticed = "This is when swfactory noticed the merge."
    found = show(client, repo, "merged", merge(5, "person"), merge(6))
    assert activity(found) == {
        "Person": [(local(at(5)), f"Merge merged {noticed}")],
        "Publish": [(local(at(6)), "Merge merged")],
    }


def test_repeated_verdicts(client: TestClient, repo: Path) -> None:
    first = verdict(30, "code", "pass", "a")
    events = [
        *checks(5, "a"),
        first,
        verdict(20, "code", "pass", "a"),
        {**first, "time": "x"},
        verdict(31, "code", "changes", "a"),
        verdict(32, "code", "pass", "b"),
        verdict(33, "ux", "pass", "a"),
        built(40),
        verdict(50, "code", "pass", "a"),
    ]
    found = activity(show(client, repo, "reviewing", *events))
    assert found["Code"] == [
        (local(at(20)), "Verdict pass"), (local(at(31)), "Verdict changes"),
        (local(at(32)), "Verdict pass"), (local(at(50)), "Verdict pass"),
    ]  # fmt: skip
    assert found["UX"] == [(local(at(33)), "Verdict pass")]
    found = activity(show(client, repo, "reviewing", {**first, "time": "x"}, first))
    assert found["Code"] == [(local(at(30)), "Verdict pass")]


def test_no_invented_activity(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "building", *TWO_ROUNDS[:3])
    panel = found.split('aria-label="Activity"')[1].split('aria-label="Review verdicts"')[0]
    assert "The builder records no events of its own." in panel
    assert 'class="chip' not in panel and "Builder" not in panel


# AC-16


@pytest.mark.parametrize("kind", ["large", "link", "folder", "fifo"])
def test_a_refused_event_log(client: TestClient, repo: Path, kind: str) -> None:
    save(repo, spec="# Title")
    file = repo / EVENTS
    if kind == "large":
        write(repo, EVENTS, GOOD.ljust(10 * MIB + 1))
    elif kind == "link":
        file.symlink_to(write(repo, "real.jsonl", GOOD))
    elif kind == "folder":
        file.mkdir()
    else:
        os.mkfifo(file)
    found = page(client)
    reasons = {"large": WHY["too_large"], "link": WHY["link"]}
    shown = text(f"</header>{found}")
    assert EVENTS in shown and reasons.get(kind, WHY["not_file"]) in shown
    assert "Title In review" in shown and UNKNOWN in shown
    assert "stages" not in found.replace("Stages and activity", "")
    assert re.findall("<h2[^>]*>(.*?)</h2>", found) == ["Review verdicts", "Diff", "Checks"]
    assert NONE not in found


@not_root
def test_an_unreadable_event_log(client: TestClient, repo: Path) -> None:
    save(repo)
    write(repo, EVENTS, GOOD).chmod(0)
    assert WHY["unreadable"] in page(client)


# AC-17, AC-18


def test_the_line_limit(repo: Path) -> None:
    path = str(repo)
    for extra, skipped in ((0, 0), (1, 1), (3, 3)):
        for end in (b"", b"\n"):
            lines = [b"old"] * extra + [b""] * (reader.LINES - 2) + [GOOD, GOOD]
            write(repo, EVENTS, b"\n".join(lines) + end)
            expected = EventLog([EVENT, EVENT], 0, 0, 0, False, skipped)
            assert reader.task_events(path, "001-a") == expected
            found = reader.records(path)
            assert isinstance(found, reader.Records) and found.events == expected
    assert reader.LINES == 120_000


def test_the_setup_check_still_reads_every_line(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "LINES", 1)
    write(repo, "factory.config.json", "{}")
    write(repo, EVENTS, raw(version=2) + b"\n" + GOOD)
    assert reader.check(str(repo)).state == "too_new"


def test_skipped_lines_are_shown(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(repo)
    monkeypatch.setattr(reader, "LINES", 2)
    log(repo, *TWO_ROUNDS)
    found = text(f"</header>{page(client)}")
    assert "Older lines that were not read: 9." in found
    assert "Earlier stages and events may be missing, and round numbers may be too low." in found
    monkeypatch.setattr(reader, "LINES", 11)
    assert "Older lines" not in page(client)


def test_unusable_lines_are_counted(client: TestClient, repo: Path) -> None:
    save(repo)
    write(repo, EVENTS, b"\n".join([b"x", b"x", raw(version=2), b"{}", GOOD, b'{"s3cret']))
    found = page(client)
    shown = text(f"</header>{found}")
    assert (
        "Lines of this repository's event log that could not be used: 2 broken, "
        "1 of an unsupported version, 1 unexpected, 1 half-written at the end."
    ) in shown
    assert activity(found) and "s3cret" not in found
    write(repo, EVENTS, b"x\n" + GOOD)
    assert "could not be used: 1 broken. The other lines are used." in text(f"</header>{page(client)}")
    write(repo, EVENTS, GOOD)
    assert "event log" not in page(client)


# AC-19, AC-20, AC-21


def test_event_text_is_escaped(client: TestClient, repo: Path) -> None:
    bad = "<img src=x onerror=alert(1)>\"&'"
    save(repo, branch=bad, state="needs_human")
    log(repo, *checks(0, "a"), verdict(5, "approver", bad, "a"), gate(bad, bad))
    found = client.get(PAGE).text
    assert "<img" not in found and found.count("&lt;img src=x") == 5
    assert not re.search(r"<style|\sstyle=|<script(?! src=)|https?://", found)
    panel = found.split("</header>")[1]
    assert not re.search(r"<(button|form|input)\b", panel)


def test_long_text_wraps() -> None:
    for selector in (".crumbs", ".stages li", ".activity section"):
        assert OURS[selector]["overflow-wrap"] == "anywhere"


def test_tasks_that_cannot_be_shown(client: TestClient, repo: Path) -> None:
    write(repo, STATUS, "{")
    write(repo, SPEC, "# Title")
    log(repo, *TWO_ROUNDS)
    assert client.get(PAGE).status_code == 404
    save(repo)
    assert client.get("/repos/9/tasks/001-a").status_code == 404
    client.cookies.clear()
    assert client.get(PAGE).status_code == 303


def test_the_call_that_reads_events(repo: Path) -> None:
    path = str(repo)
    assert reader.task_events(path, "001-a") == "missing"
    assert reader.task_events(path, "../x") == Problem(None, "invalid_id")
    assert reader.task_events(f"{path}/none", "001-a") == Problem(".", "gone")
    write(repo, EVENTS, b"\n".join([GOOD, raw(task="002-b"), b"x\n"]))
    assert reader.task_events(path, "001-a") == EventLog([EVENT], 1, 0, 0, False)


def test_events_are_read_off_the_event_loop(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(repo)
    threads: list[int] = []

    async def loop() -> None:
        threads.append(threading.get_ident())

    client.app.app.add_api_route("/loop", loop)  # type: ignore[attr-defined]
    client.get("/loop")
    real = reader.events

    def recorded(factory: int) -> Any:
        threads.append(threading.get_ident())
        return real(factory)

    monkeypatch.setattr(reader, "events", recorded)
    page(client)
    assert len(threads) == 2 and threads[0] != threads[1]


def test_many_events_take_no_longer_per_round(repo: Path) -> None:
    save(repo)
    log(repo, *(checks(number, str(number))[0] for number in range(20_000)))
    began = time.monotonic()
    found = detail.detail(Repo(1, "x", str(repo)), "001-a")
    assert found and len(found.stages) == 2 * 20_000 + 3
    assert time.monotonic() - began < 10


# AC-22, AC-25


def test_the_page_is_one_area(client: TestClient, repo: Path) -> None:
    save(repo)
    log(repo, *TWO_ROUNDS)
    found = page(client)
    main = found.split('<main id="main" tabindex="-1">')[1].split("</main>")[0].strip()
    assert main.startswith('<div id="task">') and main.endswith("</div>")
    ids = re.findall(r'\sid="([^"]+)"', client.get(PAGE).text)
    assert len(ids) == len(set(ids))


def test_the_note_for_a_task_that_cannot_be_read_is_hidden(client: TestClient, repo: Path) -> None:
    save(repo)
    [note] = re.findall(r'<p[^>]* id="stale"[^>]* hidden>(.*?)</p>', page(client))
    assert note == (
        "This task can no longer be read. What is shown may be out of date."
    )
