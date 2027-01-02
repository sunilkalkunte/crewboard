"""Turns one task's status and events into what Task detail shows."""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import NamedTuple

from app import reader
from app.reader import (
    REVIEWERS,
    Event,
    EventLog,
    File,
    Finding,
    Problem,
    Result,
    Results,
    Review,
    Round,
    Status,
)
from app.store import Repo
from app.views import STATES, Unread, explained, shown_age, shown_round

ROLES = {
    "person": ("PE", "Person"),
    "session": ("SS", "Session"),
    "spec-writer": ("SW", "Spec writer"),
    "security": ("SE", "Security"),
    "code": ("CR", "Code"),
    "ux": ("UX", "UX"),
    "approver": ("AP", "Approver"),
    "checks": ("CH", "Checks"),
    "gate": ("GA", "Gate"),
    "publish": ("PU", "Publish"),
}
LABELS = {
    "spec_written": "Spec file changed",
    "approval": "Approval",
    "build_started": "Build started",
    "checks_started": "Checks started",
    "checks_finished": "Checks finished",
    "verdict": "Verdict",
    "gate": "Gate",
    "pull_request": "Pull request",
    "ci": "CI",
    "merge": "Merge",
    "outcome": "Outcome",
}
Chip = tuple[str, str]  # word, kind
DONE, FAILED, NOW = ("Done", "ok"), ("Checks failed", "bad"), ("Now", "work")
WAITING, NEXT, LATER = ("Waiting on you", "need"), ("Next", "idle"), ("Later", "idle")
UNRECORDED = ("Not recorded", "idle")
VERDICTS = {"pass": "ok", "changes": "bad", "escalate": "need"}
UNSAVED, UNREADABLE = ("no verdict saved", "idle"), ("cannot be read", "idle")
COLOURS = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")  # and the other codes of this form
# state: the current stage, counted from the start or the end, and its chip. NEXT: none is current.
CURRENT: dict[str, tuple[int, Chip]] = {
    "awaiting_approval": (0, WAITING),
    "approved": (1, NEXT),
    "building": (1, NOW),
    "checking": (-3, NOW),
    "checks_failed": (-3, FAILED),
    "reviewing": (-3, NOW),
    "waiting_for_ci": (-1, NOW),
    "would_merge": (-1, WAITING),
    "needs_human": (-1, WAITING),
    "merged": (-1, DONE),
}


class Stage(NamedTuple):
    name: str
    recorded: bool
    start: Event | None = None
    end: Event | None = None
    note: str = ""
    chip: Chip = UNRECORDED


class Entry(NamedTuple):
    """An event as Activity shows it. The time may be, and the result is, untrusted text."""

    time: str
    label: str
    result: str
    noticed: bool  # the time of a hand merge is when swfactory noticed it


class Reviewer(NamedTuple):
    """A reviewer's newest verdict. The summary and findings are untrusted text."""

    name: str
    chip: Chip
    source: str = ""  # its round and commit, if that is not the current commit
    summary: str = ""
    findings: tuple[Finding, ...] = ()
    problem: Unread | None = None
    sha: str = ""
    links: dict[str, str] | None = None  # the files of the diff that its findings open, by path


class Earlier(NamedTuple):
    text: str
    problems: list[Unread]


class Checked(NamedTuple):
    """The checks of a round. Their text is untrusted, and the output can hold secrets."""

    round: int
    commit: str
    current: bool
    results: list[Result]
    problem: Unread | None


class Note(NamedTuple):
    """A finding in the diff. The message is untrusted text."""

    reviewer: str
    finding: Finding


class Changed(NamedTuple):
    """A file of the diff. Its text is untrusted, and can hold secrets."""

    id: str  # the same for the same path, and holds none of its text
    file: File
    notes: list[Note]  # above the lines
    inline: dict[int, list[Note]]  # by new line number


class Diff(NamedTuple):
    round: int | None = None  # None: no round that was read has one
    commit: str = ""  # "" if unknown
    files: tuple[Changed, ...] = ()
    problem: Unread | None = None


class Reviews(NamedTuple):
    round: int | None  # the highest one read
    skipped: int
    problem: Unread | None  # why the task folder cannot be listed
    reviewers: list[Reviewer]
    earlier: list[Earlier]
    checks: list[Checked]
    diff: Diff = Diff()


class Detail(NamedTuple):
    id: str
    repo: Repo
    title: str
    status: Status
    label: str
    kind: str
    round: str
    since: str
    stages: list[Stage]
    roles: list[tuple[str, str, list[Entry]]]
    log: EventLog | None
    problem: Unread | None  # why the event log cannot be used
    reviews: Reviews


def detail(repo: Repo, task_id: str) -> Detail | None:
    """Reads files, so not for the event loop. None: there is no such task, or no valid status."""
    task = reader.titled_task(repo.path, task_id)
    if not isinstance(task, reader.Task) or not isinstance(task.status, Status):
        return None
    log = reader.task_events(repo.path, task_id)
    events = log.events if isinstance(log, EventLog) else []
    stages, start = timeline(task.status.state, events)
    _, label, kind = STATES[task.status.state]
    return Detail(
        task_id, repo, task.title or task_id, task.status, label, kind,
        shown_round(task.status.round), start, stages, activity(events),
        log if isinstance(log, EventLog) else None,
        explained(repo, task_id, log) if isinstance(log, Problem) else None,
        reviews(repo, task_id, task.status.commit),
    )  # fmt: skip


def reviews(repo: Repo, task_id: str, commit: str | None) -> Reviews:
    """What the "Review verdicts", "Diff" and "Checks" panels show."""
    found = reader.task_rounds(repo.path, task_id)
    if isinstance(found, Problem):
        unread = [Reviewer(name, UNREADABLE) for name in REVIEWERS]
        return Reviews(None, 0, explained(repo, task_id, found), unread, [], [])

    def reviewer(name: str) -> Reviewer:
        for number, saved, *_ in found.rounds:
            one = saved[name]
            if isinstance(one, Problem):
                return Reviewer(name, UNREADABLE, problem=explained(repo, task_id, one))
            if isinstance(one, Review):
                current = commit and one.sha == commit
                source = "" if current else f"From round {number}, commit {one.sha[:7]}"
                chip = (one.verdict, VERDICTS[one.verdict])
                return Reviewer(
                    name, chip, source, one.summary, tuple(one.findings), sha=one.sha
                )
        return Reviewer(name, UNSAVED)

    def earlier(one: Round) -> Earlier:
        saved = [each for each in one.reviews.values() if isinstance(each, Review)]
        # A folder that cannot be read is the same problem for each reviewer.
        problems = dict.fromkeys(e for e in one.reviews.values() if isinstance(e, Problem))
        count = sum(len(each.findings) for each in saved)
        text = f"{count} finding{'' if count == 1 else 's'}" if saved or problems else UNSAVED[0]
        note = ", not counting what cannot be read" if problems else ""
        shown = [explained(repo, task_id, problem) for problem in problems]
        return Earlier(f"Round {one.number}: {text}{note}", shown)

    def checked(number: int, checks: Results | Problem) -> Checked:
        if isinstance(checks, Problem):
            return Checked(number, "", False, [], explained(repo, task_id, checks))
        results = [one._replace(output=COLOURS.sub("", one.output)) for one in checks.results]
        return Checked(number, checks.sha[:7], bool(commit) and checks.sha == commit, results, None)

    def changes(one: Round) -> Diff:
        commit = one.checks.sha if isinstance(one.checks, Results) else ""
        if isinstance(one.diff, Problem):
            return Diff(one.number, commit, problem=explained(repo, task_id, one.diff))
        same = [each for each in reviewers if commit and each.sha == commit]
        files = one.diff if isinstance(one.diff, list) else []
        return Diff(one.number, commit, tuple(placed_findings(files, same)))

    reviewers = list(map(reviewer, REVIEWERS))
    diff = next((changes(one) for one in found.rounds if one.diff != "missing"), Diff())
    # Where a path is listed twice, the entry that takes the findings has the id without a number.
    links = {one.file.path: one.id for one in diff.files if "-" not in one.id}
    reviewers = [
        one._replace(links=links) if diff.commit and one.sha == diff.commit else one
        for one in reviewers
    ]
    return Reviews(
        found.rounds[0].number if found.rounds else None, found.skipped, None,
        reviewers, list(map(earlier, found.rounds[1:])),
        [checked(one.number, one.checks) for one in found.rounds if one.checks != "missing"],
        diff,
    )  # fmt: skip


def placed_findings(files: list[File], reviewers: list[Reviewer]) -> list[Changed]:
    """The files of a diff with the findings of these reviewers."""
    # A path is listed twice if a file changed to a link, or back. Findings are for the added entry.
    owners: dict[str, int] = {}
    for number, file in enumerate(files):
        if file.path not in owners or file.kind != "deleted":
            owners[file.path] = number
    wanted: dict[str, list[Note]] = {}
    for one in reviewers:
        name = "Approver" if one.name == "approver" else f"{ROLES[one.name][1]} reviewer"
        for finding in one.findings:
            wanted.setdefault(finding.file, []).append(Note(name, finding))
    extra: Counter[str] = Counter()
    found = []
    for number, file in enumerate(files):
        key = sha256(file.path.encode()).hexdigest()[:32]
        notes: list[Note] = []
        inline: dict[int, list[Note]] = {}
        if owners[file.path] != number:
            extra[key] += 1
            key += f"-{extra[key]}"
        elif file.path in wanted:
            shown = {line.new for line in file.lines or () if line.new}
            for note in wanted[file.path]:
                place = note.finding.line
                # A deleted file has no new lines, so all of its findings go above.
                (inline.setdefault(place, []) if place in shown else notes).append(note)
        found.append(Changed(key, file, notes, inline))
    return found


def timeline(state: str, events: list[Event]) -> tuple[list[Stage], str]:
    """The stages, and how long the current one has lasted."""
    builds = [number for number, event in enumerate(events) if event.action == "build_started"]
    after = events[builds[-1] :] if builds else events
    build = after[0] if builds else None
    rounds: dict[str | None, list[Event]] = {}
    for event in after:
        if event.action == "checks_started":
            rounds.setdefault(event.commit, [])
        if event.commit in rounds:
            rounds[event.commit].append(event)

    spec, approval = first(events, "spec_written"), last(events, "approval")
    approved = "Approved by a person" if approval and state != "awaiting_approval" else ""
    stages = [
        Stage("Spec", bool(spec or approval), spec, approval, approved),
        Stage("Build", bool(build), build, first(after, "checks_started")),
    ]
    ended = verdict = None
    for number, found in enumerate(rounds.values() or [[]], 1):
        if number > 1:
            stages.append(Stage("Fix", True, ended, found[0], chip=DONE))
        reviews = [e for e in found if e.action != "verdict" or e.actor != "approver"]
        ended = last(reviews, "checks_finished", "verdict")
        finished = last(found, "checks_finished")
        failed = finished and finished.result == "failed"
        begun = first(found, "checks_started")
        chip = FAILED if failed else UNRECORDED
        stages.append(Stage(f"Review {number}", bool(found), begun, ended, chip=chip))
        verdict = last([e for e in found if e.actor == "approver"], "verdict")
    stages.append(Stage("Approver", bool(verdict), note=verdict.result if verdict else ""))
    gate, merge = last(events, "gate"), last(events, "merge")
    merged = merge if merge and merge.actor == "publish" and merge.result == "merged" else None
    stages.append(Stage("Merge", bool(gate), gate, merged, merge_note(state, merge)))

    place, now = CURRENT[state]
    if state == "reviewing" and verdict:
        place, now = -1, NEXT
    current = place % len(stages)
    shown = [
        placed(stage, number - current, now, state) for number, stage in enumerate(stages)
    ]
    if now == NEXT or state == "merged":
        return shown, ""
    start = stages[current].start
    begun_at = moment(start.time) if start else None
    since = datetime.now(UTC) - begun_at if begun_at else None
    if since is None or since < timedelta():
        return shown, "time in this stage unknown"
    return shown, f"{shown_age(since)} in this stage"


def first(events: list[Event], action: str) -> Event | None:
    return next((event for event in events if event.action == action), None)


def last(events: list[Event], *actions: str) -> Event | None:
    return next((event for event in reversed(events) if event.action in actions), None)


def merge_note(state: str, merge: Event | None) -> str:
    if state == "waiting_for_ci":
        return "Waiting for CI"
    if merge and merge.result == "merged" and merge.actor in ("publish", "person"):
        return "Merged by swfactory" if merge.actor == "publish" else "Merged by hand"
    waiting = state in ("would_merge", "needs_human")
    return "Not merged automatically" if waiting and merge and merge.result == "not merged" else ""


def placed(stage: Stage, distance: int, now: Chip, state: str) -> Stage:
    """The stage with its chip, and with its duration if it has ended. Distance: from the current."""
    chip = stage.chip
    if distance == 0:
        chip = now
    elif distance > 0:
        chip = NEXT if distance == 1 and now != NEXT else LATER
    elif chip == UNRECORDED and stage.recorded:
        chip = DONE
    ended = chip in (DONE, FAILED) and (distance != 0 or state == "merged")
    notes = [stage.note, took(stage.start, stage.end) if ended else ""]
    note = " · ".join(filter(None, notes)) if chip not in (NEXT, LATER) else ""
    return stage._replace(chip=chip, note=note)


def took(start: Event | None, end: Event | None) -> str:
    begun, ended = moment(start.time) if start else None, moment(end.time) if end else None
    if not begun or not ended or ended < begun:
        return ""
    minutes, seconds = divmod((ended - begun) // timedelta(seconds=1), 60)
    if minutes >= 60:
        return shown_age(ended - begun)
    if not minutes:
        return f"{seconds}s"
    return f"{minutes}m {seconds}s" if seconds else f"{minutes}m"


def moment(time: str) -> datetime | None:
    """In local time. None: it is not a time with a zone, or it is at the edge of the calendar."""
    try:
        found = datetime.fromisoformat(time)
        # Python takes any character between the date and the time.
        usable = "T" in time and found.tzinfo and 1 < found.year < 9999
        return found.astimezone() if usable else None
    except (ValueError, OverflowError, OSError):
        return None


def merge_time(event: Event) -> datetime | None:
    """When GitHub says the pull request was merged. None: it was not merged, or has no usable time."""
    merged = (event.action, event.result) == ("merge", "merged")
    return moment(event.merged_at) if merged and event.merged_at else None


def activity(events: list[Event]) -> list[tuple[str, str, list[Entry]]]:
    columns: dict[str, list[Event]] = {role: [] for role in ROLES}
    for event in once(events):
        columns[event.actor].append(event)
    return [(*ROLES[role], list(map(entry, found))) for role, found in columns.items() if found]


def once(events: list[Event]) -> list[Event]:
    """The events of a log, with a verdict that one build of a task repeats only once."""
    found: list[Event] = []
    seen: dict[tuple[str, int, str, str | None, str], int] = {}
    builds: Counter[str] = Counter()
    for event in events:
        builds[event.task] += event.action == "build_started"
        if event.action == "verdict":
            key = (event.task, builds[event.task], event.actor, event.commit, event.result)
            place = seen.setdefault(key, len(found))
            if place < len(found):
                found[place] = min(found[place], event, key=when)
                continue
        found.append(event)
    return found


def when(event: Event) -> tuple[bool, datetime | None]:
    found = moment(event.time)
    return found is None, found


def entry(event: Event) -> Entry:
    noticed = (event.actor, event.action, event.result) == ("person", "merge", "merged")
    return Entry(shown_time(event.time), LABELS[event.action], event.result, noticed)


def shown_time(time: str) -> str:
    found = moment(time)
    return f"{found:%Y-%m-%d %H:%M:%S}" if found else time
