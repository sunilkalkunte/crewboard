"""Turns the event logs and Crewboard's own actions into what Audit shows."""

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import NamedTuple
from urllib.parse import urlencode

from app import reader
from app.detail import ROLES, entry, merge_time, moment, once, shown_time
from app.reader import REVIEWERS, TASK, Event, EventLog, Problem
from app.store import Action, Repo
from app.views import Unread, explained

LIMIT = 500  # rows shown, the newest
HEADER = "time,event,task,repo,who,who_type,model,commit,result"
FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n")  # what a spreadsheet may run starts with one
AGENTS = ("spec-writer", *REVIEWERS)
SYSTEM = ("session", "checks", "gate", "publish")
ACTIONS = {"add_repo": "Added repository", "remove_repo": "Removed repository"}
KINDS = {
    "pass": "ok", "passed": "ok", "merged": "ok", "changes": "bad", "failed": "bad",
    "escalate": "need", "needs human": "need",
}  # fmt: skip


class Record(NamedTuple):
    """An event or an action, with the filter values that select it."""

    when: datetime | None  # of a merge: its merge time, if it has one
    repo: Repo
    source: Event | Action
    task: str  # "" if it has no valid task id
    who: str


class Row(NamedTuple):
    """A record as the table shows it. "" for what is absent. Its text is untrusted."""

    time: str
    event: str
    noticed: bool  # the time of a hand merge is when swfactory noticed it
    missing: bool  # a merge without a merge time
    task: str
    link: str  # sets the task filter, "" without a valid task id
    repo: str
    who: str
    type: str
    model: str
    commit: str
    result: str
    kind: str


class Audit(NamedTuple):
    read: str
    repos: dict[str, str]  # the choices of each filter: their text by value
    tasks: dict[str, str]
    people: dict[str, dict[str, str]]  # by group
    chosen: dict[str, str]
    unknown: bool  # the address has a filter value that is not a choice
    records: list[Record]  # every one that matches
    rows: list[Row]  # the newest of them
    total: int
    unread: list[tuple[str, Unread]]  # with the label of the repo
    partial: list[tuple[str, EventLog]]  # the logs with lines that are not used


def audit(repos: list[Repo], actions: list[Action], wanted: Mapping[str, str]) -> Audit:
    """Reads files, so not for the event loop."""
    read = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    registered = {repo.id for repo in repos}
    # The last action of a repo that is no longer registered is its removal.
    removed = {one.repo.id: one for one in actions if one.repo.id not in registered}
    everyone = [*sorted(repos, key=place), *sorted((one.repo for one in removed.values()), key=place)]
    labels = labelled(everyone, removed)
    records, unread, partial = [], [], []
    for repo in repos:
        log = reader.all_events(repo.path)
        if isinstance(log, Problem):
            unread.append((labels[repo.id], explained(repo, None, log)))
        elif isinstance(log, EventLog):
            if log.broken or log.unsupported or log.unexpected or log.half_written or log.skipped:
                partial.append((labels[repo.id], log))
            for event in reversed(once(log.events)):
                task = f"{repo.id}-{event.task}" if TASK.fullmatch(event.task) else ""
                who = f"actor:{event.actor}"
                when = merge_time(event) or moment(event.time)
                records.append(Record(when, repo, event, task, who))
    for one in reversed(actions):
        records.append(Record(moment(one.at), one.repo, one, "", f"name:{one.person}"))
    # Both sorts keep the order of equal records, so the one written later stays first.
    records.sort(key=lambda record: place(record.repo))
    records.sort(key=lambda record: (record.when is not None, record.when), reverse=True)

    tasks = {
        record.task: f"{record.source.task} · {labels[record.repo.id]}"
        for record in sorted(records, key=lambda record: (place(record.repo), record.task))
        if record.task and isinstance(record.source, Event)
    }
    repo_id, _, task_id = wanted.get("task", "").partition("-")
    if TASK.fullmatch(task_id) and repo_id in map(str, registered):
        tasks.setdefault(f"{repo_id}-{task_id}", f"{task_id} · {labels[int(repo_id)]}")
    names = sorted({one.person for one in actions})
    people = {
        "People": {f"name:{name}": name for name in names} | {"actor:person": "person (terminal)"},
        "Agents": {f"actor:{actor}": ROLES[actor][1] for actor in AGENTS},
        "System": {f"actor:{actor}": ROLES[actor][1] for actor in SYSTEM},
    }
    choices = {
        "repo": {str(repo.id): labels[repo.id] for repo in everyone},
        "task": tasks,
        "who": {value: name for group in people.values() for value, name in group.items()},
    }
    given = {name: wanted[name] for name in choices if wanted.get(name)}
    chosen = {name: value for name, value in given.items() if value in choices[name]}
    found = [
        record for record in records
        if chosen.get("repo") in (None, str(record.repo.id))
        and chosen.get("task") in (None, record.task)
        and chosen.get("who") in (None, record.who)
    ]  # fmt: skip
    return Audit(
        read, choices["repo"], tasks, people, chosen, chosen != given,
        found, [row(record, labels[record.repo.id], chosen) for record in found[:LIMIT]],
        len(records), unread, partial,
    )  # fmt: skip


def place(repo: Repo) -> tuple[str, str, int]:
    return repo.name, repo.path, repo.id


def labelled(repos: list[Repo], removed: dict[int, Action]) -> dict[int, str]:
    """A name for each repo that no other one has."""
    names = Counter(repo.name for repo in repos)
    paths = Counter(repo.path for repo in repos)
    labels = {}
    for repo in repos:
        label = f"{repo.name} · {repo.path}" if names[repo.name] > 1 else repo.name
        if repo.id in removed:
            label += " · removed"
            if paths[repo.path] > 1:
                label += f" {shown_time(removed[repo.id].at)}"
        labels[repo.id] = label
    return labels


def row(record: Record, repo: str, chosen: dict[str, str]) -> Row:
    one = record.source
    if isinstance(one, Action):
        return Row(
            shown_time(one.at), ACTIONS[one.action], False, False, "", "", repo, one.person, "person",
            "", "", "Done", "idle",
        )  # fmt: skip
    time, label, result, noticed = entry(one)
    missing = False
    if (one.action, one.result) == ("merge", "merged"):
        missing = not merge_time(one)
        if one.merged_at and not missing:
            time, noticed = shown_time(one.merged_at), False
    if (one.actor, one.action) == ("session", "spec_written"):
        label += " (by session)"
    who, kind = ROLES[one.actor][1], "agent" if one.actor in AGENTS else "system"
    if one.actor == "person":
        who, kind = "person", "terminal"
    link = f"/audit?{urlencode(chosen | {'task': record.task})}" if record.task else ""
    return Row(
        time, label, noticed, missing, one.task, link, repo, who, kind, one.model or "",
        (one.commit or "")[:7], result,
        "idle" if one.action == "outcome" else KINDS.get(result, "idle"),
    )  # fmt: skip


def export(repos: list[Repo], actions: list[Action], wanted: Mapping[str, str]) -> bytes | None:
    """Every matching record as CSV. None: a filter is not recognised. Not for the event loop."""
    found = audit(repos, actions, wanted)
    if found.unknown:
        return None
    lines = [line(record, found.repos[str(record.repo.id)]) for record in found.records]
    # With a byte order mark, without which Excel does not read UTF-8.
    return "".join(f"{one}\r\n" for one in (HEADER, *lines)).encode("utf-8-sig")


def line(record: Record, repo: str) -> str:
    shown = row(record, repo, {})
    time = record.when.isoformat() if record.when else shown.time
    event = shown.event + (" (time is when swfactory noticed it)" if shown.noticed else "")
    event += " (merge time: Data missing)" if shown.missing else ""
    commit = record.source.commit if isinstance(record.source, Event) else ""
    values = (
        time, event, shown.task, repo, shown.who, shown.type, shown.model, commit or "", shown.result,
    )  # fmt: skip
    return ",".join(map(quoted, values))


def quoted(value: str) -> str:
    """A CSV field that a spreadsheet does not run as a formula."""
    safe = f"'{value}" if value.startswith(FORMULA) else value
    return '"' + safe.replace('"', '""') + '"'
