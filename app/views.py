"""Turns the records of the registered repositories into what the pages show."""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from app import reader
from app.reader import Problem, Reason, Status
from app.store import Repo

COLUMNS = ("Open", "In progress", "Waiting on you", "Done")
# state: column, label, kind of chip
STATES = {
    "approved": ("Open", "Approved, not started", "idle"),
    "building": ("In progress", "Building", "work"),
    "checking": ("In progress", "Checking", "work"),
    "checks_failed": ("In progress", "Checks failed", "bad"),
    "reviewing": ("In progress", "In review", "work"),
    "waiting_for_ci": ("In progress", "Waiting for CI", "work"),
    "awaiting_approval": ("Waiting on you", "Approve spec", "need"),
    "would_merge": ("Waiting on you", "Ready to merge", "ok"),
    "needs_human": ("Waiting on you", "Needs human", "bad"),
    "merged": ("Done", "Merged", "ok"),
}
WHY: dict[Reason, str] = {
    "invalid_id": "This is not a task id.",
    "gone": "There is no folder at the registered path, or the path goes through a link.",
    "unreadable": "Crewboard cannot open or read this.",
    "link": "This is a link, and Crewboard does not follow links.",
    "not_folder": "This is not a folder.",
    "not_file": "This is not a regular file.",
    "too_large": "This file is too large.",
    "empty": "This file is empty.",
    "invalid": "This file does not hold a valid JSON object.",
    "not_diff": "Crewboard cannot read this file as a Git diff.",
    "not_text": "This file is not valid UTF-8 text.",
    "unsupported_version": "This file uses a format version that Crewboard does not support.",
    "unexpected": "This file has unexpected content.",
}
# state of a task that waits for the person: what is needed, the link's text, the page under the task
NEEDS = {
    "awaiting_approval": ("Approve the spec", "Review spec", "/spec"),
    "would_merge": ("Ready to merge", "Open task", ""),
    "needs_human": ("Needs human: check the task", "Open task", ""),
}
MINUTE = timedelta(minutes=1)


class Card(NamedTuple):
    repo: Repo
    id: str
    title: str
    label: str
    kind: str
    age: str
    round: str
    risk: str | None


class Need(NamedTuple):
    """A task that waits for the person. The reasons are untrusted: escape them, never store or log."""

    card: Card
    state: str
    what: str
    link: str
    address: str
    reasons: list[str]


class Unread(NamedTuple):
    """Something that cannot be shown as a card."""

    repo: Repo
    id: str | None  # None for a whole repo
    path: str
    reason: str
    field: str | None = None


class Board(NamedTuple):
    columns: dict[str, list[Card]]
    unread: list[Unread]
    waiting: list[Need]  # longest ago first

    @property
    def headline(self) -> str:
        if self.waiting:
            count = len(self.waiting)
            return "1 thing needs you." if count == 1 else f"{count} things need you."
        if self.unread:
            return "Nothing needs you in the tasks Crewboard could read."
        return "Nothing needs you."

    @property
    def escalated(self) -> list[Need]:
        return self.only("needs_human")

    @property
    def inbox_label(self) -> str:
        """The accessible name of the Inbox link."""
        count = len(self.escalated)
        if not count:
            return "Inbox"
        return f"Inbox, {count} {'task needs' if count == 1 else 'tasks need'} a human"

    @property
    def also(self) -> list[tuple[str, str]]:
        """What the Inbox counts but does not list: a word for the element id, and the text."""
        counts = [
            ("spec", len(self.only("awaiting_approval"))),
            ("merge", len(self.only("would_merge"))),
        ]
        return [(word, f"{n} {word}{'' if n == 1 else 's'}") for word, n in counts if n]

    def only(self, state: str) -> list[Need]:
        return [need for need in self.waiting if need.state == state]


def board(repos: list[Repo]) -> Board:
    """Reads files, so not for the event loop."""
    records: list[tuple[Repo, str, str, Status]] = []
    unread = []
    for repo in repos:
        found = reader.board(repo.path)
        if isinstance(found, Problem):
            unread.append(explained(repo, None, found))
            continue
        for name, task in found.items():
            if isinstance(task.status, Status):
                records.append((repo, name, task.title or name, task.status))
            elif isinstance(task.status, Problem):
                unread.append(explained(repo, name, task.status))
            else:
                path = f".factory/{name}/status.json"
                unread.append(Unread(repo, name, path, "No status recorded"))
    # After reading, so that a file written in the meantime is not in the future.
    now = datetime.now(UTC)

    def order(record: tuple[Repo, str, str, Status]) -> tuple[bool, timedelta, str, str, str]:
        repo, name, _, status = record
        since = age(status.updated, now)
        return since is None, since or timedelta(), repo.name, repo.path, name

    columns: dict[str, list[Card]] = {name: [] for name in COLUMNS}
    waiting: list[tuple[timedelta | None, Need]] = []
    for repo, name, title, status in sorted(records, key=order):
        column, label, kind = STATES[status.state]
        since = age(status.updated, now)
        card = Card(
            repo, name, title, label, kind, shown_age(since), shown_round(status.round),
            status.risk,
        )  # fmt: skip
        columns[column].append(card)
        if status.state in NEEDS:
            what, link, below = NEEDS[status.state]
            if status.state == "awaiting_approval" and status.risk:
                what += f" ({status.risk} risk)"
            address = f"/repos/{repo.id}/tasks/{name}{below}"
            waiting.append((since, Need(card, status.state, what, link, address, status.reasons)))
    # The sort is stable, so ties stay in the order of the cards: repo name, repo path, task id.
    waiting.sort(key=lambda entry: (entry[0] is None, -(entry[0] or timedelta())))
    return Board(columns, unread, [need for _, need in waiting])


def explained(repo: Repo, name: str | None, problem: Problem) -> Unread:
    path = "repository folder" if problem.path in (".", None) else problem.path
    return Unread(repo, name, path, WHY[problem.reason], problem.field)


def age(updated: str, now: datetime) -> timedelta | None:
    """None: it is not a time with a zone, or it is in the future."""
    try:
        since = now - datetime.fromisoformat(updated)
    except (ValueError, TypeError):  # TypeError: it has no time zone
        return None
    # Python takes any character between the date and the time.
    return since if "T" in updated and since >= timedelta() else None


def shown_age(since: timedelta | None) -> str:
    if since is None:
        return "age unknown"
    hours, minutes = divmod(since // MINUTE, 60)
    if hours >= 24:
        return f"{hours // 24}d"
    if hours:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    return f"{minutes}m" if minutes else "<1m"


def shown_round(number: int) -> str:
    if not number:
        return "no round checked yet"
    return f"round {number} of 3" if number <= 3 else f"round {number}"
