"""Lead time on Metrics, merge times and outcome events on Audit. Numbers: the 016 spec.

The layout was left to a person.
"""

import os
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app import metrics, web
from app.reader import EventLog
from tests import test_audit, test_metrics, test_task
from tests.test_access import new_client, sign_in
from tests.test_audit import NEWEST
from tests.test_board import registered, save
from tests.test_export import download, exported, own
from tests.test_metrics import FIRST, LEAD, cards, links, on, rows, words
from tests.test_reader import EVENT, NOT_TEXT, events, line
from tests.test_shell import OURS, Outline
from tests.test_task import (
    BAD_TIMES,
    TWO_ROUNDS,
    approval,
    at,
    gate,
    local,
    log,
    merge,
    one,
)

ROOT = Path(__file__).parent.parent
HOUR = 3600
NOTICED = "This is when swfactory noticed the merge."
MISSING = "Merge time: Data missing"
HOW = (
    "How this is calculated: each task's time starts at the latest approval of its spec at or before "
    "the merge, and ends at the merge time that GitHub reported. Lead time is the median of these "
    "times: the middle value, or the mean of the middle two."
)
NOTE = (
    "Lead time runs from Approved to Merged. Finished is the time of the latest gate result: it "
    "decides which period a task is in, and is not where its lead time ends."
)
END = f"Shown with no change from the previous period. Time from approving the spec to merging. {HOW}"
NO_DATA = f"Lead time No data Data missing {{}}{END}"
Events = list[dict[str, Any]]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "code/ledger-web")


def reached(
    when: float | str, merged: float | str, actor: str = "publish", result: str = "merged"
) -> dict[str, Any]:
    """A merge event that is recorded at one time and has another as its merge time."""
    time = merged if isinstance(merged, str) else at(merged)
    return {**merge(when, actor, result), "merged_at": time}


def task(name: str, *found: dict[str, Any]) -> Events:
    return [{**event, "task": name} for event in found]


def timed(name: str, seconds: float, gated: float | str = 900) -> Events:
    """A counted task with this lead time."""
    return task(name, approval(0), gate(gated), reached(999_999, seconds))


def lead(client: TestClient, **choices: str) -> str:
    return words(cards(test_metrics.everything(client, **choices))[LEAD])


def value(client: TestClient) -> str:
    [found] = re.findall(r'<p class="value">(.*?)</p>', cards(test_metrics.everything(client))[LEAD])
    return found


def audited(client: TestClient) -> list[list[str]]:
    return test_audit.events(test_audit.show(client))


# AC-1, AC-2


def test_the_reader_keeps_the_merge_time(tmp_path: Path) -> None:
    times = ["2026-01-01T00:00:00Z", "", "not a date"]
    found = events(tmp_path, b"\n".join([line(), *(line(merged_at=time) for time in times)]))
    assert found == EventLog(
        [EVENT, *(EVENT._replace(merged_at=time) for time in times)], 0, 0, 0, False
    )
    assert EVENT.merged_at is None


def test_a_merge_time_that_is_not_text(tmp_path: Path) -> None:
    lines = [line(merged_at=value) for value in [None, 1.5, *NOT_TEXT]]
    assert events(tmp_path, b"\n".join(lines)) == EventLog([], 0, 0, len(lines), False)
    assert events(tmp_path, line(version=2, merged_at=1)) == EventLog([], 0, 1, 0, False)


def test_the_reader_accepts_outcomes(tmp_path: Path) -> None:
    found = events(tmp_path, line(action="outcome", result="fine"))
    assert found == EventLog([EVENT._replace(action="outcome", result="fine")], 0, 0, 0, False)


# AC-3, AC-4


def test_outcomes_are_listed(client: TestClient, repo: Path) -> None:
    # The last three have a colour on other events.
    results = ["fine", "fix", "reverted", "fine", "<b>x", "merged", "failed", "needs human"]
    outcomes = [one(number, "person", "outcome", said) for number, said in enumerate(results)]
    page = test_task.show(client, repo, "merged", *outcomes)
    assert test_task.activity(page) == {
        "Person": [(local(at(n)), f"Outcome {said}") for n, said in enumerate(results)]
    }
    assert "<b>x" not in page
    page = test_audit.show(client)
    assert [(row[1], row[6]) for row in test_audit.events(page)] == [
        ("Outcome", said) for said in results[::-1]
    ]
    for said in results:
        assert f'<span class="chip idle">{escape(said)}</span>' in page
    assert [(row["event"], row["result"]) for row in own(exported(client))] == [
        ("Outcome", said) for said in results[::-1]
    ]


def test_outcomes_change_nothing_else(client: TestClient, repo: Path) -> None:
    before = [*TWO_ROUNDS, reached(700, 690)]
    outcomes = [one(n, "person", "outcome", said, "b") for n, said in ((800, "fix"), (5, "failed"))]

    def shown(*found: dict[str, Any]) -> list[object]:
        stages = test_task.stages(test_task.show(client, repo, "merged", *found))
        lists = [test_metrics.everything(client, list=name) for name in ("open", "lead")]
        return [stages, *([cards(page), rows(page)] for page in lists)]

    assert shown(*before) == shown(*before, *outcomes) == shown(*outcomes, *before)
    log(repo, *outcomes)
    assert test_metrics.NONE_YET in test_metrics.everything(client)


# AC-5, AC-6


@pytest.mark.parametrize("actor", ["publish", "person"])
def test_a_merge_has_its_merge_time(client: TestClient, repo: Path, actor: str) -> None:
    log(repo, one(10, "gate", "gate"), one(30, "checks", "ci"), reached(50, 20, actor))
    found = audited(client)
    assert [(row[0], row[1]) for row in found] == [
        (local(at(30)), "CI"), (local(at(20)), "Merge"), (local(at(10)), "Gate"),
    ]  # fmt: skip
    log(repo, reached("no time", "2026-01-01T12:00:00+02:00", actor))
    assert audited(client)[0][:2] == [local(at(0)), "Merge"]


@pytest.mark.parametrize("bad", [None, *BAD_TIMES])
def test_a_merge_without_a_merge_time(client: TestClient, repo: Path, bad: str | None) -> None:
    extra = {} if bad is None else {"merged_at": bad}
    for actor, text in (("publish", MISSING), ("person", f"{NOTICED} {MISSING}")):
        log(repo, one(10, "gate", "gate"), {**merge(20, actor), **extra}, one(30, "checks", "ci"))
        assert audited(client)[1][:2] == [local(at(20)), f"Merge {text}"]


def test_what_is_not_a_merge_is_not_moved(client: TestClient, repo: Path) -> None:
    others = [
        reached(20, 5, "publish", "not merged"), merge(20, "person", "not merged"),
        {**one(20, "gate", "gate", "merged"), "merged_at": at(5)},
    ]  # fmt: skip
    for other in others:
        log(repo, one(10, "checks", "ci"), other)
        found = audited(client)[0]
        assert found[0] == local(at(20)) and found[1] in ("Merge", "Gate")


def test_the_limit_follows_the_merge_time(client: TestClient, repo: Path) -> None:
    others = [one(number, "checks", "ci") for number in range(1, 500)]
    log(repo, *others, reached(1000, 0))
    page = test_audit.show(client)
    assert NEWEST in page and "Merge" not in [row[1] for row in test_audit.events(page)]
    log(repo, *others, reached(0, 1000))
    assert audited(client)[0][1] == "Merge"


# AC-7


def test_the_export_has_the_merge_time(client: TestClient, repo: Path) -> None:
    log(repo, reached(50, 20), reached(60, 10, "person"), merge(30), merge(5, "person"),
        merge(1, "person", "not merged"))  # fmt: skip
    found = own(exported(client))
    assert [(row["time"], row["event"]) for row in found] == [
        (datetime.fromisoformat(at(when)).astimezone().isoformat(), event)
        for when, event in (
            (30, "Merge (merge time: Data missing)"), (20, "Merge"), (10, "Merge"),
            (5, "Merge (time is when swfactory noticed it) (merge time: Data missing)"),
            (1, "Merge"),
        )
    ]  # fmt: skip
    assert [local(row["time"]) for row in found] == [row[0] for row in audited(client)]
    header = "\ufefftime,event,task,repo,who,who_type,model,commit,result\r\n"
    assert download(client).decode().startswith(header)


# AC-8


def test_task_detail_is_unchanged(client: TestClient, repo: Path) -> None:
    for actor in ("publish", "person"):
        pages = [
            test_task.show(client, repo, "merged", *TWO_ROUNDS, event)
            for event in (merge(900, actor), reached(900, 700, actor))
        ]
        assert test_task.stages(pages[0]) == test_task.stages(pages[1])
        entry = f"Merge merged{f' {NOTICED}' if actor == 'person' else ''}"
        for page in pages:
            assert (local(at(900)), entry) in test_task.activity(page)[actor.capitalize()]
            assert MISSING not in page


# AC-9


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        ([5.2 * HOUR], "5.2 h"), ([0], "0.0 h"), ([179], "0.0 h"), ([180], "0.1 h"),
        ([900], "0.3 h"), ([100 * HOUR], "100.0 h"),
        ([9 * HOUR, HOUR, 2 * HOUR], "2.0 h"), ([HOUR, 2 * HOUR, 4 * HOUR, 90 * HOUR], "3.0 h"),
        # Rounded first, these would be 0.0 and 0.1, and their mean 0.1.
        ([100, 200], "0.0 h"),
    ],
)  # fmt: skip
def test_the_median(client: TestClient, repo: Path, seconds: list[float], expected: str) -> None:
    log(repo, *(event for n, each in enumerate(seconds) for event in timed(f"{n:03}-a", each)))
    count = len(seconds)
    shown = (
        f"Lead time {expected} Median of {count} merged task{'' if count == 1 else 's'} {END} "
        f"See the {count} task{'' if count == 1 else 's'} counted"
    )
    assert lead(client) == shown
    assert "Data missing" not in shown


def test_the_period_is_that_of_the_gate(client: TestClient, repo: Path) -> None:
    def early(name: str, gated: int, approved: int, merged: int) -> Events:
        return task(name, approval(on(approved)), gate(on(gated)), reached(on(0), on(merged)))

    log(repo, *early("001-a", 5, 50, 40), *early("002-b", 40, 7, 5))
    page = test_metrics.show(client, list="lead")
    assert [row[0] for row in rows(page)] == ["001-a"]
    assert "Median of 1 merged task " in words(cards(page)[LEAD])
    assert "Median of 2 merged tasks" in lead(client)
    log(repo, *early("001-a", 5, 7, 6), *({**event, "task": "001-a"} for event in [merge(on(0))]))
    assert "Data missing, left out: 1." in lead(client, range="30")


# AC-10


@pytest.mark.parametrize(
    ("found", "expected"),
    [
        ([approval(0), approval(HOUR), gate(1), reached(1, 3 * HOUR)], "2.0 h"),
        ([approval(0), gate(1), reached(1, 3 * HOUR), approval(4 * HOUR)], "3.0 h"),
        ([approval(0), approval(4 * HOUR), gate(1), reached(1, 3 * HOUR)], "3.0 h"),
        ([approval(0), approval("no time"), gate(1), reached(1, 3 * HOUR)], "3.0 h"),
        ([approval(3 * HOUR), gate(1), reached(1, 3 * HOUR)], "0.0 h"),
        # The approval may be logged after the gate event, and the merge before it.
        ([gate(1), approval(HOUR), reached(1, 3 * HOUR)], "2.0 h"),
        ([approval(0), reached(1, 3 * HOUR), gate(1)], "3.0 h"),
        # The latest merge event counts.
        ([approval(0), gate(1), reached(1, 3 * HOUR), reached(1, 5 * HOUR)], "5.0 h"),
        ([approval(0), gate(1), merge(1, result="not merged"), reached(1, HOUR, "person")], "1.0 h"),
    ],
)
def test_the_lead_time_of_a_task(
    client: TestClient, repo: Path, found: Events, expected: str
) -> None:
    log(repo, *found)
    assert value(client) == expected


def test_what_is_not_a_merged_task(client: TestClient, repo: Path) -> None:
    log(
        repo, *task("001-a", approval(0), reached(1, HOUR)),
        *task("002-b", approval(0), gate(1), reached(1, HOUR), merge(2, result="not merged")),
        *task("003-c", approval(0), gate(1)),
    )  # fmt: skip
    assert lead(client) == NO_DATA.format("No merged task in this period. ")


# AC-11, AC-12


def test_what_is_left_out(client: TestClient, repo: Path) -> None:
    untimed = [
        *task("001-a", approval(0), gate(1), merge(1)),
        *task("002-b", gate(1), {**merge(1), "merged_at": "no time"}),
        *task("003-c", approval(0), gate(1), reached(1, HOUR), merge(2)),
    ]
    unapproved = task("004-d", approval(2 * HOUR), approval("no time"), gate(1), reached(1, HOUR))
    missing, none = "Data missing, left out: 3. ", "No approval time recorded, left out: 1. "
    for found, texts in (
        (untimed, missing), (unapproved, none), ([*untimed, *unapproved], missing + none),
    ):  # fmt: skip
        log(repo, *found)
        assert lead(client) == NO_DATA.format(texts)
        page = test_metrics.everything(client, list="lead")
        assert "<table" not in page and not links(cards(page)[LEAD])
        log(repo, *found, *timed("005-e", HOUR))
        assert lead(client) == (
            f"Lead time 1.0 h Median of 1 merged task {texts}{END} See the 1 task counted"
        )
        assert 'class="chip idle">Data missing' not in test_metrics.everything(client)


def test_no_task_in_the_period(client: TestClient, repo: Path) -> None:
    log(repo, *timed("001-a", HOUR))
    page = test_metrics.show(client, list="lead")
    assert words(cards(page)[LEAD]) == NO_DATA.format("No merged task in this period. ")
    assert "<table" not in page


# AC-13


def test_the_explanation_is_plain_text(client: TestClient, repo: Path) -> None:
    for found in (timed("001-a", HOUR), task("001-a", gate(1))):
        log(repo, *found)
        card = cards(test_metrics.everything(client))[LEAD]
        assert not re.search(r"<details|\btitle=|\bhidden|unseen", card)
        assert "hand merge" not in card and "gent time" not in card and "aiting" not in card


# AC-14, AC-15


def test_the_lead_time_list(client: TestClient, repo: Path) -> None:
    save(repo, spec="# A <b>title")
    log(
        repo, *timed("001-a", 5.2 * HOUR, 900), *timed("002-b", HOUR, 1000),
        *task("003-c", gate(950), merge(1)), *task("004-d", gate(950), reached(1, HOUR)),
        *task("005-e", gate(950)),
    )  # fmt: skip
    page = test_metrics.everything(client)
    assert "<table" not in page and NOTE not in page
    address = links(cards(page)[LEAD])["See the 2 tasks counted"]
    assert address == "/metrics?repo=1&range=all&list=lead#counted"
    page = client.get(address).text.split("</header>")[1]
    assert re.findall(r"<h2[^>]*>([^<]*counted[^<]*)</h2>", page) == [
        "Lead time: 2 tasks counted, 2 left out"
    ]
    assert re.findall(r'<th scope="col">(.*?)</th>', page) == [
        "Task", "Title", "Finished", "Outcome", "Approved", "Merged", "Lead time",
    ]  # fmt: skip
    start = local(at(0))
    assert rows(page) == [
        ["002-b", "002-b", local(at(1000)), "Merged", start, local(at(HOUR)), "1.0 h"],
        ["001-a", "A <b>title", local(at(900)), "Merged", start, local(at(5.2 * HOUR)), "5.2 h"],
    ]
    assert NOTE in words(page) and page.count("<table") == 1
    assert links(page)["Close list"] == "/metrics?repo=1&range=all"
    log(repo, *timed("001-a", HOUR))
    page = test_metrics.everything(client, list="lead")
    assert ">Lead time: 1 task counted</h2>" in page


def test_the_lists_are_apart(client: TestClient, repo: Path) -> None:
    log(repo, *timed("001-a", HOUR), *task("002-b", gate(1)))
    page = test_metrics.everything(client, list="open")
    assert "First-round pass rate: 0 tasks counted, 2 left out</h2>" in page
    assert page.count("<table") == 1 and len(rows(page)) == 2 and NOTE not in page
    log(repo, *test_metrics.finished("001-a"), *timed("001-a", HOUR))
    names = [
        attrs["aria-label"] for tag, attrs, shown in Outline(test_metrics.everything(client)).found
        if tag == "a" and shown.startswith("See the")
    ]  # fmt: skip
    assert names == [
        "See the 1 task counted for lead time", "See the 1 task counted for the first-round pass rate",
    ]  # fmt: skip
    log(repo, *task("002-b", gate(1)))
    card = cards(test_metrics.everything(client))[FIRST]
    assert 'aria-label="See the tasks left out for the first-round pass rate"' in card


def test_what_the_list_opens(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(repo, spec="# Title")
    opened: list[str] = []
    real = os.open

    def recorded(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        opened.append(path)
        return real(path, flags, *args, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", recorded)
    for found, titles in ((task("001-a", gate(1), merge(1)), False), (timed("001-a", HOUR), True)):
        log(repo, *found)
        opened.clear()
        metrics.metrics([web.Repo(1, "a", str(repo))], {"range": "all", "list": "lead"})
        assert "events.jsonl" in opened and ("spec.md" in opened) == titles


# AC-16


def test_a_median_of_few_tasks(client: TestClient, repo: Path) -> None:
    log(repo, *timed("001-a", HOUR))
    page = words(test_metrics.everything(client))
    assert (
        "Too few tasks Only 1 finished task in this period. Rates are shown as counts, "
        "with no change from the previous period."
    ) in page
    assert "Lead time 1.0 h Median of 1 merged task" in page


# AC-17: a person checks the layout


def test_the_list_scrolls_in_its_own_area(client: TestClient, repo: Path) -> None:
    log(repo, *timed("001-a", HOUR))
    page = test_metrics.everything(client, list="lead")
    assert '<div class="counted" role="region" aria-label="Tasks counted" tabindex="0">' in page
    assert OURS[".counted"]["overflow-x"] == "auto"
    # The note is not in that area, so it wraps on a narrow window.
    assert page.index("Lead time runs from") < page.index('<div class="counted"')
    ids = re.findall(r'\sid="([^"]+)"', page)
    assert len(ids) == len(set(ids)) and "counted" in ids


# AC-18, AC-20, AC-22


def test_the_documents() -> None:
    gaps = (ROOT / "docs/swfactory-gaps.md").read_text()
    assert gaps.split("\n")[2] == (
        "Checked against swfactory `cc5b536` (plugin 0.1.0). Only the merge time in G1 and G11 was "
        "re-checked against swfactory 0.7.0."
    )
    for name in ("G1", "G11"):
        [row] = [row for row in gaps.split("\n") if row.startswith(f"| {name} |")]
        assert "0.7.0" in row and "merged_at" in row and "stays open" not in row
    changes = (ROOT / "CHANGELOG.md").read_text()
    for change in (
        (
            "A Metrics page with lead time, from a spec's approval to the merge, and the first-round "
            "pass rate, for one repository."
        ),
        "Audit shows when a merge happened, where swfactory records it, and lists outcome events.",
    ):
        assert change in " ".join(changes.split("## Unreleased")[1].split())
