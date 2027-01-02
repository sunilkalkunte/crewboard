"""Turns the event log of one repository into what Metrics shows."""

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from statistics import median
from typing import NamedTuple

from app import reader
from app.audit import labelled, place
from app.detail import last, merge_time, moment, shown_time
from app.reader import REVIEWERS, TASK, Event, EventLog, Problem
from app.store import Repo
from app.views import Unread, explained

RANGES = {"30": "Last 30 days", "90": "Last 90 days", "all": "All time"}
LISTS = ("open", "lead")  # in the address: of the first-round pass rate, and of lead time
FEW = 10  # finished tasks, below which the page says that there are too few


class Finished(NamedTuple):
    """A task with a gate event. Its title and time are untrusted text."""

    id: str
    title: str
    when: datetime | None  # of its latest gate event, None if the time is unusable
    time: str
    merged: bool
    rounds: int  # 0: not recorded
    passed: bool  # in the last round
    approved: str  # where its lead time starts, "" without one
    reached: str  # its merge time, "" without one
    lead: timedelta | None  # None: not counted in the lead time

    @property
    def hours(self) -> str:
        return shown_hours(self.lead.total_seconds()) if self.lead is not None else ""


class Metrics(NamedTuple):
    read: str
    repos: dict[str, str]  # the choices: their text by value
    repo: Repo | None = None  # None: none is registered
    range: str = "30"
    unknown: bool = False  # the address has a repo or range that is not a choice
    period: str = ""
    log: EventLog | None = None
    problem: Unread | None = None  # why the event log cannot be used
    any: bool = False  # the repo has a finished task, in the period or not
    undated: int = 0  # finished tasks whose time is unusable
    tasks: Sequence[Finished] = ()  # those in the period, the newest first
    open: str = ""  # which list of them is shown

    @property
    def merged(self) -> list[Finished]:
        return [task for task in self.tasks if task.merged]

    @property
    def leads(self) -> list[Finished]:
        return [task for task in self.tasks if task.lead is not None]

    @property
    def untimed(self) -> int:
        return sum(not task.reached for task in self.merged)

    @property
    def unapproved(self) -> int:
        return len(self.merged) - len(self.leads) - self.untimed

    @property
    def median(self) -> str:
        """Of at least one lead time."""
        return shown_hours(median(t.lead.total_seconds() for t in self.tasks if t.lead is not None))

    @property
    def counted(self) -> int:
        return sum(task.rounds > 0 for task in self.tasks)

    @property
    def first(self) -> int:
        return sum(task.passed and task.rounds == 1 for task in self.tasks)

    @property
    def counts(self) -> list[tuple[str, int]]:
        passed = Counter(task.rounds for task in self.tasks if task.passed)
        found = [(f"Passed in round {n}", passed[n]) for n in sorted({1, 2, 3, *passed})]
        return [*found, ("Did not pass", self.counted - passed.total())]

    @property
    def few(self) -> bool:
        return 0 < len(self.tasks) < FEW

    @property
    def partial(self) -> bool:
        """Whether the log has lines that are not used."""
        log = self.log
        return log is not None and bool(
            log.broken or log.unsupported or log.unexpected or log.half_written or log.skipped
        )


def metrics(repos: list[Repo], wanted: Mapping[str, str]) -> Metrics:
    """Reads files, so not for the event loop."""
    ordered = sorted(repos, key=place)
    labels = labelled(ordered, {})
    choices = {str(repo.id): labels[repo.id] for repo in ordered}
    log = None
    if ordered:
        repo = next((one for one in ordered if str(one.id) == wanted.get("repo")), ordered[0])
        log = reader.all_events(repo.path)
    now = datetime.now()
    read = f"{shown_day(now)}, {now:%H:%M}"
    if not ordered:
        return Metrics(read, choices)

    name = wanted.get("range", "")
    unknown = bool(wanted.get("repo") and wanted["repo"] not in choices or name and name not in RANGES)
    name = name if name in RANGES else "30"
    first = None if name == "all" else now.date() - timedelta(days=int(name) - 1)
    period = f"{shown_day(first)} to {shown_day(now)}" if first else RANGES[name]
    shown = Metrics(read, choices, repo, name, unknown, period)
    if isinstance(log, Problem):
        problem = explained(repo, None, log)
        # The folder itself has no path within the repo.
        return shown._replace(problem=problem._replace(path=repo.path) if log.path == "." else problem)
    if not isinstance(log, EventLog):
        return shown
    every = finished(log.events)
    tasks = [
        task for task in every
        if not first or task.when and first <= task.when.date() <= now.date()
    ]  # fmt: skip
    shown = shown._replace(
        log=log, any=bool(every), undated=sum(not task.when for task in every), tasks=tasks
    )
    listed = wanted.get("list", "")
    if listed not in LISTS or not (shown.leads if listed == "lead" else tasks):
        return shown
    return shown._replace(tasks=titled(repo, tasks), open=listed)


def finished(events: list[Event]) -> list[Finished]:
    """The tasks with a gate event, the newest first. Without a title."""
    tasks: dict[str, list[Event]] = {}
    gates: dict[str, int] = {}  # where the latest one is in the events of its task
    for event in events:
        if TASK.fullmatch(event.task):
            found = tasks.setdefault(event.task, [])
            if event.action == "gate":
                # Taken out and put back, so that the order is that of the latest gate events.
                gates.pop(event.task, None)
                gates[event.task] = len(found)
            found.append(event)
    done = []
    for name, number in reversed(gates.items()):
        found = tasks[name]
        gate, merge = found[number], last(found, "merge")
        merged = merge is not None and merge.result == "merged"
        when = moment(gate.time)
        rounds, passed = result(found[:number])
        done.append(Finished(
            name, name, when, shown_time(gate.time), merged, rounds, passed, *lead_time(found, merge)
        ))  # fmt: skip
    # Equal times stay in this order: the one that is later in the log first.
    return sorted(done, key=lambda task: (task.when is not None, task.when), reverse=True)


def result(events: list[Event]) -> tuple[int, bool]:
    """The number of rounds before a gate event, and whether the last one passed."""
    builds = [number for number, event in enumerate(events) if event.action == "build_started"]
    span = events[builds[-1] :] if builds else events
    # An event without a commit does not say which round it belongs to.
    rounds = list(dict.fromkeys(e.commit for e in span if e.action == "checks_started" and e.commit))
    if not rounds:
        return 0, False
    latest = [event for event in span if event.commit == rounds[-1]]
    checked = last(latest, "checks_finished")
    # By reviewer, so a later verdict takes the place of an earlier one, or of its copy.
    verdicts = {e.actor: e.result for e in latest if e.action == "verdict" and e.actor in REVIEWERS}
    passed = checked is not None and checked.result == "passed"
    return len(rounds), passed and "changes" not in verdicts.values()


def lead_time(events: list[Event], merge: Event | None) -> tuple[str, str, timedelta | None]:
    """When a task was approved and merged, and the time between them."""
    ended = merge_time(merge) if merge else None
    if not merge or not merge.merged_at or not ended:
        return "", "", None
    reached = shown_time(merge.merged_at)
    for event in reversed(events):
        begun = moment(event.time) if event.action == "approval" else None
        if begun and begun <= ended:
            return shown_time(event.time), reached, ended - begun
    return "", reached, None


def shown_hours(seconds: float) -> str:
    return f"{int(seconds / 360 + 0.5) / 10:.1f} h"  # a half is rounded up


def titled(repo: Repo, tasks: list[Finished]) -> list[Finished]:
    """With the titles that the Board shows."""
    found = reader.board(repo.path)
    if isinstance(found, Problem):
        return tasks
    titles = {name: one.title for name, one in found.items() if one.title}
    return [task._replace(title=titles.get(task.id, task.id)) for task in tasks]


def shown_day(day: date) -> str:
    return f"{day.day} {day:%B %Y}"
