"""The only code that reads files in a registered repository. All of their content is untrusted."""

import errno
import json
import os
import re
import stat
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal, NamedTuple

VERSION = 1
SMALL = 1_048_576
LARGE = 10_485_760
LINES = 120_000  # of the event log, the newest
TASK = re.compile("[a-z0-9][a-z0-9-]*")
FRONT_MATTER = re.compile(r"---[ \t\r]*\n(.*?^---[ \t\r]*$)?", re.DOTALL | re.MULTILINE)
TITLE = re.compile("^# (.*)", re.MULTILINE)
ROUND = re.compile("round-([1-9][0-9]*)")
ROUNDS = 10  # of a task, the newest
REVIEWERS = ("security", "code", "ux", "approver")
LONGEST_TITLE = 200
LONGEST_DIFF = 1500  # lines of one file
# What git writes before the lines of a file, in its order
HEADER = re.compile(r"""diff --git (?P<names>.+)
(?:(?P<kind>new|deleted) file mode [0-7]+
|(?P<mode>old) mode [0-7]+
new mode [0-7]+
)?(?:similarity index (?P<alike>[0-9]+)%
(?P<moved>rename|copy) from (?P<was>.+)
(?P=moved) to (?P<now>.+)
|dissimilarity index [0-9]+%
)?(?:index (?P<before>[0-9a-f]+)\.\.(?P<after>[0-9a-f]+)(?: [0-7]+)?
)?(?:Binary files (?P<binary>.+) differ
|--- (?P<minus>.+)
\+\+\+ (?P<plus>.+)
(?=@@ ))?""")
HUNK = re.compile(
    r"(@@ -([0-9]{1,9})(?:,([0-9]{1,9}))? \+([0-9]{1,9})(?:,([0-9]{1,9}))? @@.*)\n"
)
NO_NEWLINE = "\\ No newline at end of file"
MOVES = {"new": "added", "deleted": "deleted", "rename": "renamed", "copy": "copied"}
EMPTY = (  # the hash of an empty file, in both of git's formats
    "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813",
)
QUOTED = re.compile(r'"((?:[^"\\]|\\(?:[abtnvfr"\\]|[0-3][0-7]{2}))*+)"')
ESCAPE = re.compile(rb"\\([0-7]{3}|.)")
ESCAPES = dict(zip(b'abtnvfr"\\', b'\a\b\t\n\v\f\r"\\', strict=True))
# O_PATH on Linux, and O_SEARCH on macOS, which Python does not name. Neither needs permission to
# list the folder. With O_NOFOLLOW, a link is refused.
FOLDER = getattr(os, "O_PATH", 0x40000000) | os.O_DIRECTORY | os.O_NOFOLLOW
SURROGATE = re.compile("[\ud800-\udfff]")  # cannot be written as UTF-8
GONE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)

Rule = Callable[[Any], bool]
Missing = Literal["missing"]
Mark = tuple[int, ...] | int | None  # what a file is like, or the number of a system error
Reason = Literal[
    "invalid_id",
    "gone",  # the repo folder: not there, not a folder, or behind a link
    "unreadable",
    "link",
    "not_folder",
    "not_file",
    "too_large",
    "empty",
    "invalid",  # not a JSON object
    "not_diff",
    "not_text",
    "unsupported_version",
    "unexpected",  # content: the problem names the field
]


class Broken(Exception):
    """A file, or content in one, that Crewboard refuses."""

    def __init__(self, reason: Reason, field: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.field = field


BROKEN = (OSError, Broken)


class Problem(NamedTuple):
    """Why something cannot be used. Never holds content of a file."""

    path: str | None  # within the repo, "." for the repo folder, None for an invalid id
    reason: Reason
    field: str | None = None


class Check(NamedTuple):
    name: str
    exit_code: int


class Verdict(NamedTuple):
    verdict: str
    blocking: int
    advisory: int


class Status(NamedTuple):
    """A status.json. Its text is untrusted: escape it."""

    version: int
    id: str
    state: str
    risk: str | None
    round: int
    branch: str | None
    commit: str | None
    checks: list[Check]
    verdicts: dict[str, Verdict]
    changed_lines: int | None
    reasons: list[str]
    ci: str | None
    pr: str | None
    updated: str


class Event(NamedTuple):
    """A line of events.jsonl. Its text is untrusted: escape it."""

    version: int
    time: str
    task: str
    actor: str
    model: str | None
    commit: str | None
    action: str
    result: str
    merged_at: str | None = None  # only some merge events have it


class EventLog(NamedTuple):
    events: list[Event]
    broken: int
    unsupported: int
    unexpected: int
    half_written: bool
    skipped: int = 0  # older lines, not parsed


class Finding(NamedTuple):
    severity: str
    file: str
    line: int  # 0: none is given
    message: str


class Review(NamedTuple):
    """A reviewer's verdict file. Its text is untrusted: escape it."""

    sha: str
    verdict: str
    summary: str
    findings: list[Finding]


class Result(NamedTuple):
    name: str
    command: str
    exit_code: int
    output: str


class Results(NamedTuple):
    """A checks.json. Its text is untrusted, and the output can hold secrets: never store or log it."""

    sha: str
    results: list[Result]


class Line(NamedTuple):
    sign: str  # "+", "-" or " ", "@" for the start of a hunk, "\\" for a missing final newline
    text: str
    old: int | None = None
    new: int | None = None


class File(NamedTuple):
    """A changed file in a diff. Its text is untrusted, and can hold secrets: never store or log it."""

    path: str  # the new one, unless it is deleted
    kind: str  # "added", "deleted", "renamed", "copied" or ""
    was: str  # the old path of a renamed or copied file
    binary: bool
    added: int
    removed: int
    lines: list[Line] | None  # None: more than LONGEST_DIFF


class Round(NamedTuple):
    number: int
    reviews: dict[str, Review | Missing | Problem]  # by reviewer
    checks: Results | Missing | Problem
    diff: list[File] | Missing | Problem = "missing"  # read for the latest round that has one


class Rounds(NamedTuple):
    rounds: list[Round]  # the latest first
    skipped: int = 0  # older folders, not opened


class Records(NamedTuple):
    tasks: dict[str, Status | Missing | Problem] | Problem
    events: EventLog | Missing | Problem


class Task(NamedTuple):
    """A task as the Board shows it. The title is untrusted: escape it."""

    status: Status | Missing | Problem
    title: str | None = None  # None: spec.md gives none


class Spec(NamedTuple):
    """A spec.md. The text is untrusted: escape it."""

    text: str


class Setup(NamedTuple):
    state: str  # "gone", "missing", "unreadable", "too_new" or "" for none of these
    unchecked: bool = False


def check(path: str) -> Setup:
    """What Projects shows about the repository at a registered path."""
    try:
        repo = enter(path)
    except OSError as error:
        return Setup("gone" if error.errno in GONE else "unreadable")
    try:
        parse(read(repo, "factory.config.json", SMALL))
        found = set(versions(repo))
    except FileNotFoundError:
        return Setup("missing")
    except BROKEN:
        return Setup("unreadable")
    finally:
        os.close(repo)
    return Setup("too_new" if found - {VERSION, None} else "", None in found)


def enter(path: str) -> int:
    """Opens a folder one step at a time, so that a link anywhere in its path is refused."""
    folder = os.open("/", FOLDER)
    # The last "." is for Linux, where only a step from a folder shows that it cannot be searched.
    for part in [*path.split("/"), "."]:
        if part:
            try:
                below = os.open(part, FOLDER, dir_fd=folder)
            finally:
                os.close(folder)
            folder = below
    return folder


@contextmanager
def opened(parent: int, name: str, flags: int) -> Iterator[int]:
    folder = os.open(name, flags, dir_fd=parent)
    try:
        yield folder
    finally:
        os.close(folder)


def read(folder: int, name: str, limit: int) -> bytes:
    def opener(name: str, flags: int) -> int:
        # O_NONBLOCK, because opening a FIFO would wait for a writer.
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)

    with open(name, "rb", opener=opener) as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise Broken("not_file")
        data = file.read(limit + 1)
    if len(data) > limit:
        raise Broken("too_large")
    return data


def refuse(constant: str) -> None:
    raise Broken("invalid")


JSON = json.JSONDecoder(parse_constant=refuse)


def decode(data: bytes) -> Any:
    try:
        return JSON.decode(data.decode())
    except (ValueError, RecursionError):  # RecursionError: nested too deep
        raise Broken("invalid") from None


def parse(data: bytes) -> dict[str, Any]:
    value = decode(data)
    if not isinstance(value, dict):
        raise Broken("invalid")
    return value


def version(data: bytes) -> int | None:
    try:
        found = parse(data).get("version")
    except BROKEN:
        return None
    return found if type(found) is int else None  # True is an int too


def versions(repo: int) -> Iterator[int | None]:
    """The version of each status file and event. None stands for one that cannot be checked."""
    try:
        with opened(repo, ".factory", FOLDER) as factory:
            yield from event_versions(factory)
            yield from status_versions(factory)
    except FileNotFoundError:
        pass
    except OSError:
        yield None


def event_versions(factory: int) -> Iterator[int | None]:
    try:
        # As a set, because equal lines need checking once. Not splitlines, which splits at more.
        for line in set(read(factory, "events.jsonl", LARGE).split(b"\n")):
            if line.strip(b" \t\r"):
                yield version(line)
    except FileNotFoundError:
        pass
    except BROKEN:
        yield None


def task_names(factory: int) -> list[str]:
    with opened(factory, ".", os.O_RDONLY | os.O_DIRECTORY) as listing:
        return sorted(filter(TASK.fullmatch, os.listdir(listing)))


def status_versions(factory: int) -> Iterator[int | None]:
    for name in task_names(factory):
        try:
            mode = os.stat(name, dir_fd=factory, follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
                with opened(factory, name, FOLDER) as task:
                    yield version(read(task, "status.json", SMALL))
        except FileNotFoundError:
            pass
        except BROKEN:
            yield None


def records(path: str) -> Records | Problem:
    """The tasks and the event log of the repository at a registered path."""
    return inside(
        path, lambda folder: Records(tasks(folder), events(folder)), Records({}, "missing")
    )


def task(path: str, task_id: str) -> Status | Missing | Problem:
    """One task of the repository at a registered path."""
    if not TASK.fullmatch(task_id):
        return Problem(None, "invalid_id")
    return inside(path, lambda folder: status(folder, task_id), "missing")


def board(path: str) -> dict[str, Task] | Problem:
    """The tasks of the repository at a registered path, without its event log."""

    def use(factory: int) -> dict[str, Task] | Problem:
        found = tasks(factory)
        if isinstance(found, Problem):
            return found
        titled = {name: with_title(factory, name, one) for name, one in found.items()}
        return {name: one for name, one in titled.items() if one}

    return inside(path, use, {})


def titled_task(path: str, task_id: str) -> Task | Problem | None:
    """One task as the Board shows it. None: there is no such task."""
    if not TASK.fullmatch(task_id):
        return Problem(None, "invalid_id")
    return inside(
        path, lambda folder: with_title(folder, task_id, status(folder, task_id)), None
    )


def all_events(path: str) -> EventLog | Missing | Problem:
    """The event log of the repository at a registered path."""
    return inside(path, events, "missing")


def task_events(path: str, task_id: str) -> EventLog | Missing | Problem:
    """The event log with the events of one task. The counts are of the whole log."""
    if not TASK.fullmatch(task_id):
        return Problem(None, "invalid_id")
    found = all_events(path)
    if not isinstance(found, EventLog):
        return found
    return found._replace(events=[event for event in found.events if event.task == task_id])


def task_rounds(path: str, task_id: str) -> Rounds | Problem:
    """The verdicts, check results and newest diff of one task."""
    if not TASK.fullmatch(task_id):
        return Problem(None, "invalid_id")
    return inside(path, lambda folder: rounds(folder, task_id), Rounds([]))


def task_spec(path: str, task_id: str) -> Spec | Missing | Problem:
    """The whole spec of one task."""
    if not TASK.fullmatch(task_id):
        return Problem(None, "invalid_id")
    return inside(path, lambda folder: spec(folder, task_id), "missing")


def with_title(factory: int, name: str, found: Status | Missing | Problem) -> Task | None:
    """None: the folder holds neither a status.json nor a spec.md."""
    if isinstance(found, Problem):
        return Task(found)
    try:
        with below(factory, name) as folder:
            if found == "missing":
                return Task(found) if kind(folder, "spec.md") is not None else None
            return Task(found, title(read(folder, "spec.md", SMALL)))
    except (*BROKEN, UnicodeDecodeError):
        return None if found == "missing" else Task(found)


def watch(path: str) -> dict[str, list[Mark]] | Missing | Problem:
    """Differs from an earlier call when board() may give something else. Opens folders only."""

    def use(factory: int) -> dict[str, list[Mark]] | Problem:
        try:
            return {name: marks(factory, name) for name in task_names(factory)}
        except OSError:
            return Problem(".factory", "unreadable")

    return inside(path, use, "missing")


def marks(factory: int, name: str) -> list[Mark]:
    found = [mark(factory, name)]
    if kind(factory, name) == stat.S_IFDIR:
        try:
            with opened(factory, name, FOLDER) as folder:
                found += [mark(folder, "status.json"), mark(folder, "spec.md")]
        except OSError as error:
            found.append(error.errno)
    return found


def mark(folder: int, name: str) -> Mark:
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except OSError as error:
        return error.errno
    if stat.S_ISDIR(info.st_mode):  # its times also change with files that the Board does not use
        return info.st_mode, info.st_ino
    return info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def title(spec: bytes) -> str | None:
    text = spec.decode()
    start = 0
    if front_matter := FRONT_MATTER.match(text):
        if front_matter[1] is None:  # it never ends
            return None
        start = front_matter.end()
    line = TITLE.search(text, start)
    found = line[1].strip() if line else ""
    return f"{found[:LONGEST_TITLE]}…" if len(found) > LONGEST_TITLE else found or None


def inside[T](path: str, use: Callable[[int], T], missing: T) -> T | Problem:
    """What `use` makes of the .factory folder, or the problem that keeps it from being opened."""
    try:
        repo = enter(path)
    except OSError as error:
        return Problem(".", "gone" if error.errno in GONE else "unreadable")
    try:
        with below(repo, ".factory") as factory:
            return use(factory)
    except FileNotFoundError:
        return missing
    except Broken as error:
        return Problem(".factory", error.reason)
    finally:
        os.close(repo)


@contextmanager
def below(parent: int, name: str) -> Iterator[int]:
    with explained(parent, name, stat.S_IFDIR), opened(parent, name, FOLDER) as folder:
        os.stat(".", dir_fd=folder)  # Linux also opens a folder that cannot be searched
        yield folder


@contextmanager
def explained(folder: int, name: str, wanted: int) -> Iterator[None]:
    """Gives the reason for a system error, whose number differs between systems."""
    try:
        yield
    except FileNotFoundError:
        raise
    except OSError:
        found = kind(folder, name)
        if found == stat.S_IFLNK:
            raise Broken("link") from None
        if found in (wanted, None):
            raise Broken("unreadable") from None
        raise Broken("not_folder" if wanted == stat.S_IFDIR else "not_file") from None


def kind(folder: int, name: str) -> int | None:
    try:
        return stat.S_IFMT(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except OSError:
        return None


def tasks(factory: int) -> dict[str, Status | Missing | Problem] | Problem:
    try:
        names = task_names(factory)
    except OSError:
        return Problem(".factory", "unreadable")
    # None: it cannot be told what this is, and status() finds out why.
    kinds = (stat.S_IFDIR, stat.S_IFLNK, None)
    return {name: status(factory, name) for name in names if kind(factory, name) in kinds}


def status(factory: int, name: str) -> Status | Missing | Problem:
    path = f".factory/{name}"
    try:
        with below(factory, name) as folder:
            path += "/status.json"
            with explained(folder, "status.json", stat.S_IFREG):
                data = read(folder, "status.json", SMALL)
        if not data:
            raise Broken("empty")
        found = pick(parse(data), STATUS | {"id": lambda value: value == name})
    except FileNotFoundError:
        return "missing"
    except Broken as error:
        return Problem(path, error.reason, error.field)
    found["checks"] = [Check(one["name"], one["exit_code"]) for one in found["checks"]]
    found["verdicts"] = {
        key: Verdict(one["verdict"], one["blocking"], one["advisory"])
        for key, one in found["verdicts"].items()
    }
    return Status(**found)


def spec(factory: int, name: str) -> Spec | Missing | Problem:
    path = f".factory/{name}"
    try:
        with below(factory, name) as folder:
            path += "/spec.md"
            with explained(folder, "spec.md", stat.S_IFREG):
                data = read(folder, "spec.md", SMALL)
        if not data:
            raise Broken("empty")
        return Spec(data.decode())
    except FileNotFoundError:
        return "missing"
    except UnicodeDecodeError:
        return Problem(path, "not_text")
    except Broken as error:
        return Problem(path, error.reason)


def events(factory: int) -> EventLog | Missing | Problem:
    try:
        with explained(factory, "events.jsonl", stat.S_IFREG):
            data = read(factory, "events.jsonl", LARGE)
    except FileNotFoundError:
        return "missing"
    except Broken as error:
        return Problem(".factory/events.jsonl", error.reason)
    wanted = LINES + data.endswith(b"\n")  # what follows a final newline is not a line
    *lines, last = data.rsplit(b"\n", wanted)
    older = lines.pop(0).count(b"\n") + 1 if len(lines) == wanted else 0
    half_written = False
    try:
        if last.strip(b" \t\r"):
            decode(last)
            lines.append(last)
    except Broken:
        half_written = True
    kept = []
    skipped: Counter[Reason] = Counter()
    for line in lines:
        if line.strip(b" \t\r"):
            try:
                found = parse(line)
                kept.append(Event(**pick(found, MERGED if "merged_at" in found else EVENT)))
            except Broken as error:
                skipped[error.reason] += 1
    return EventLog(
        kept,
        broken=skipped["invalid"],
        unsupported=skipped["unsupported_version"],
        unexpected=skipped["unexpected"],
        half_written=half_written,
        skipped=older,
    )


def rounds(factory: int, name: str) -> Rounds | Problem:
    path = f".factory/{name}"
    try:
        with below(factory, name) as task:
            with opened(task, ".", os.O_RDONLY | os.O_DIRECTORY) as listing:
                names = filter(None, map(ROUND.fullmatch, os.listdir(listing)))
            numbers = sorted((int(name[1]) for name in names), reverse=True)
            found: list[Round] = []
            for number in numbers[:ROUNDS]:
                wanted = all(one.diff == "missing" for one in found)
                if one := one_round(task, path, number, wanted):
                    found.append(one)
    except FileNotFoundError:
        return Rounds([])
    except Broken as error:
        return Problem(path, error.reason)
    return Rounds(found, len(numbers[ROUNDS:]))


def one_round(task: int, path: str, number: int, wanted: bool) -> Round | None:
    """None: the folder holds neither a verdict file nor a checks.json."""
    name = f"round-{number}"
    path = f"{path}/{name}"
    try:
        with below(task, name) as folder:
            reviews: dict[str, Review | Missing | Problem] = {
                reviewer: review(folder, path, reviewer) for reviewer in REVIEWERS
            }
            checks = results(folder, path)
            if all(found == "missing" for found in (checks, *reviews.values())):
                return None
            return Round(number, reviews, checks, diff(folder, path) if wanted else "missing")
    except FileNotFoundError:
        return None
    except Broken as error:
        problem = Problem(path, error.reason)
        reviews = dict.fromkeys(REVIEWERS, problem)
        return Round(number, reviews, problem, problem if wanted else "missing")


def review(folder: int, path: str, reviewer: str) -> Review | Missing | Problem:
    rules = {"reviewer": lambda value: value == reviewer} | REVIEW
    found = unversioned(folder, path, f"{reviewer}.json", SMALL, rules)
    if not isinstance(found, dict):
        return found
    findings = [Finding(*(one[name] for name in FINDING)) for one in found["findings"]]
    return Review(found["sha"], found["verdict"], found["summary"], findings)


def results(folder: int, path: str) -> Results | Missing | Problem:
    found = unversioned(folder, path, "checks.json", LARGE, RESULTS)
    if not isinstance(found, dict):
        return found
    return Results(
        found["sha"], [Result(*(one[name] for name in RESULT)) for one in found["results"]]
    )


def diff(folder: int, path: str) -> list[File] | Missing | Problem:
    try:
        with explained(folder, "diff.patch", stat.S_IFREG):
            data = read(folder, "diff.patch", LARGE)
        return list(changed(data.decode(errors="replace")))
    except FileNotFoundError:
        return "missing"
    except Broken as error:
        return Problem(f"{path}/diff.patch", error.reason)


def changed(patch: str) -> Iterator[File]:
    """The files of a patch. Anything that git would not write refuses it, so nothing is left out."""
    place = 0
    while place < len(patch):
        header = HEADER.match(patch, place)
        if not header:
            raise Broken("not_diff")
        path, was = paths(header)
        lines, added, removed, place = hunks(patch, header.end())
        if lines != [] and not header["minus"]:
            raise Broken("not_diff")
        kind = MOVES.get(header["moved"] or header["kind"], "")
        yield File(path, kind, was, bool(header["binary"]), added, removed, lines)


def paths(header: re.Match[str]) -> tuple[str, str]:
    """The path of a file, and its old one if it moved. Every place that names them must agree."""
    was, now = header["was"], header["now"]
    if not header["moved"]:  # both names are the same, so each is half of the line
        name = header["names"][: len(header["names"]) // 2]
        was = now = name.replace("a/", "", 1)
    old, new = (
        f'"{side}{name[1:]}' if name.startswith('"') else side + name
        for side, name in (("a/", was), ("b/", now))
    )
    ends = (
        "/dev/null" if header["kind"] == "new" else old,
        "/dev/null" if header["kind"] == "deleted" else new,
    )
    if header["minus"]:  # a name with a space ends in a tab here
        right = ends == (header["minus"].removesuffix("\t"), header["plus"].removesuffix("\t"))
    elif header["binary"]:
        right = header["binary"] == " and ".join(ends)
    elif header["before"]:  # without lines, the content must be empty
        hashes = (header["before"], header["after"])
        right = all(not one.strip("0") or any(e.startswith(one) for e in EMPTY) for one in hashes)
    else:
        right = header["alike"] == "100" or bool(header["mode"] and not header["moved"])
    if not right or header["names"] != f"{old} {new}":
        raise Broken("not_diff")
    return unquoted(now), unquoted(was) if header["moved"] else ""


def unquoted(name: str) -> str:
    if name.startswith('"'):
        quoted = QUOTED.fullmatch(name)
        if not quoted:
            raise Broken("not_diff")
        name = ESCAPE.sub(
            lambda one: bytes([int(one[1], 8) if len(one[1]) == 3 else ESCAPES[one[1][0]]]),
            quoted[1].encode(),
        ).decode(errors="replace")
    if not name:
        raise Broken("not_diff")
    return name


def hunks(patch: str, place: int) -> tuple[list[Line] | None, int, int, int]:
    """The lines of a file, how many are added and removed, and where the next file starts."""
    lines: list[Line] = []
    counts = {"+": 0, "-": 0, " ": 0}
    total = 0
    old = new = 1
    while hunk := HUNK.match(patch, place):
        place = hunk.end()
        olds, news = int(hunk[3] or 1), int(hunk[5] or 1)
        # Without lines of its own, a side gives the number of the line before.
        starts = int(hunk[2]) + (not olds), int(hunk[4]) + (not news)
        if starts[0] < old or starts[1] < new or not olds + news:
            raise Broken("not_diff")
        old, new = starts
        last_old, last_new = old + olds, new + news
        line = Line("@", hunk[1])
        lines.append(line)
        while old < last_old or new < last_new or patch.startswith("\\", place):
            end = patch.find("\n", place)
            sign = patch[place] if end > place else " "  # git can leave out the space
            text = patch[place + 1 : end]
            if end < 0 or sign not in "+- \\":
                raise Broken("not_diff")
            if sign == "\\":
                if patch[place:end] != NO_NEWLINE or line.sign in "@\\":
                    raise Broken("not_diff")
                line = Line(sign, NO_NEWLINE)
            else:
                line = Line(sign, text, None if sign == "+" else old, None if sign == "-" else new)
                counts[sign] += 1
                total += 1
            place = end + 1
            old += sign in "- "
            new += sign in "+ "
            if old > last_old or new > last_new:
                raise Broken("not_diff")
            if total <= LONGEST_DIFF:
                lines.append(line)
    return lines if total <= LONGEST_DIFF else None, counts["+"], counts["-"], place


def unversioned(
    folder: int, path: str, name: str, limit: int, rules: Mapping[str, Rule]
) -> dict[str, Any] | Missing | Problem:
    """The fields of a file in a round folder. These files carry no version."""
    try:
        with explained(folder, name, stat.S_IFREG):
            data = read(folder, name, limit)
        if not data:
            raise Broken("empty")
        return fields(parse(data), rules)
    except FileNotFoundError:
        return "missing"
    except Broken as error:
        return Problem(f"{path}/{name}", error.reason, error.field)


def pick(value: dict[str, Any], rules: Mapping[str, Rule]) -> dict[str, Any]:
    """The version and the fields that have a rule. The first one that is wrong refuses them all."""
    found = value.get("version")
    if type(found) is not int:
        raise Broken("unexpected", "version")
    if found != VERSION:
        raise Broken("unsupported_version")
    return {"version": found} | fields(value, rules)


def fields(value: dict[str, Any], rules: Mapping[str, Rule]) -> dict[str, Any]:
    for name, rule in rules.items():
        if name not in value or not rule(value[name]):
            raise Broken("unexpected", name)
    return {name: value[name] for name in rules}


def is_text(value: Any) -> bool:
    return isinstance(value, str) and not SURROGATE.search(value)


def is_integer(value: Any) -> bool:
    return type(value) is int  # True is an int too


def is_count(value: Any) -> bool:
    return is_integer(value) and value >= 0


def one_of(*values: str | None) -> Rule:
    return lambda value: value in values  # a tuple, because a list or object has no hash


def or_null(rule: Rule) -> Rule:
    return lambda value: value is None or rule(value)


def list_of(rule: Rule) -> Rule:
    return lambda value: isinstance(value, list) and all(map(rule, value))


def object_with(rules: Mapping[str, Rule]) -> Rule:
    return lambda value: (
        isinstance(value, dict)
        and all(name in value and rule(value[name]) for name, rule in rules.items())
    )


is_check = object_with({"name": is_text, "exit_code": is_integer})
is_verdict = object_with(
    {"verdict": one_of("pass", "changes", "escalate"), "blocking": is_count, "advisory": is_count}
)


def are_verdicts(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and all(map(is_text, value))
        and all(map(is_verdict, value.values()))
    )


# In the order in which a wrong field is named
STATUS: dict[str, Rule] = {
    "id": is_text,
    "state": one_of(
        "awaiting_approval", "approved", "building", "checking", "checks_failed", "reviewing",
        "waiting_for_ci", "would_merge", "needs_human", "merged",
    ),
    "risk": one_of("low", "high", None),
    "round": is_count,
    "branch": or_null(is_text),
    "commit": or_null(is_text),
    "checks": list_of(is_check),
    "verdicts": are_verdicts,
    "changed_lines": or_null(is_count),
    "reasons": list_of(is_text),
    "ci": or_null(is_text),
    "pr": or_null(is_text),
    "updated": is_text,
}  # fmt: skip
EVENT: dict[str, Rule] = {
    "time": is_text,
    "task": is_text,
    "actor": one_of(
        "person", "session", "spec-writer", "security", "code", "ux", "approver", "checks",
        "gate", "publish",
    ),
    "model": or_null(is_text),
    "commit": or_null(is_text),
    "action": one_of(
        "spec_written", "approval", "build_started", "checks_started", "checks_finished",
        "verdict", "gate", "pull_request", "ci", "merge", "outcome",
    ),
    "result": is_text,
}  # fmt: skip
MERGED = EVENT | {"merged_at": is_text}
FINDING: dict[str, Rule] = {
    "severity": one_of("blocking", "advisory"),
    "file": is_text,
    "line": is_count,
    "message": is_text,
}
REVIEW: dict[str, Rule] = {
    "sha": is_text,
    "verdict": one_of("pass", "changes", "escalate"),
    "summary": is_text,
    "findings": list_of(object_with(FINDING)),
}
RESULT: dict[str, Rule] = {
    "name": is_text,
    "command": is_text,
    "exit_code": is_integer,
    "output": is_text,
}
RESULTS: dict[str, Rule] = {
    "sha": is_text,
    "passed": lambda value: isinstance(value, bool),
    "results": list_of(object_with(RESULT)),
}
