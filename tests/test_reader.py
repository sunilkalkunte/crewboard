"""The records and problems of a repo's status files and event log. Numbers are of the F05 spec."""

import json
import logging
import os
import socket
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app import reader
from app.reader import Check, Event, EventLog, Problem, Records, Status, Verdict
from tests.test_setup import CONFIG, DEEP, EVENTS, MIB, STATUS, not_root, write

TASK = ".factory/001-a"
RECORD: dict[str, Any] = {
    "version": 1,
    "id": "001-a",
    "state": "reviewing",
    "risk": "low",
    "round": 2,
    "branch": "factory/001-a",
    "commit": "abc",
    "checks": [{"name": "test", "exit_code": -1}],
    "verdicts": {"code": {"verdict": "changes", "blocking": 1, "advisory": 0}},
    "changed_lines": 12,
    "reasons": ["Too large"],
    "ci": "passed",
    "pr": "https://example.com/1",
    "updated": "2026-01-01T00:00:00Z",
}
VALID = Status(
    **{
        **RECORD,
        "checks": [Check("test", -1)],
        "verdicts": {"code": Verdict("changes", 1, 0)},
    }
)
LINE: dict[str, Any] = {
    "version": 1,
    "time": "2026-01-01T00:00:00Z",
    "task": "001-a",
    "actor": "spec-writer",
    "model": "opus",
    "commit": "abc",
    "action": "spec_written",
    "result": "done",
}
EVENT = Event(**LINE)
GOOD = json.dumps(LINE).encode()
NO_EVENTS = EventLog([], 0, 0, 0, False)
SURROGATE = "\ud800"  # json.dumps writes it as \ud800


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Without a factory.config.json, which is not needed."""
    folder = tmp_path / "repo"
    folder.mkdir()
    return folder


def status(repo: Path, content: str | bytes | dict[str, Any]) -> Status | Problem | str:
    """What both ways of reading a task give for this status file."""
    write(repo, STATUS, json.dumps(content) if isinstance(content, dict) else content)
    return task(repo)


def task(repo: Path) -> Status | Problem | str:
    found = everything(repo)
    assert isinstance(found.tasks, dict)
    assert reader.task(str(repo), "001-a") == found.tasks["001-a"]
    return found.tasks["001-a"]


def everything(repo: Path) -> Records:
    found = reader.records(str(repo))
    assert isinstance(found, Records)
    return found


def events(repo: Path, content: bytes) -> EventLog | Problem | str:
    write(repo, EVENTS, content)
    return everything(repo).events


def unexpected(field: str) -> Problem:
    return Problem(STATUS, "unexpected", field)


# AC-1


def test_what_is_opened(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(repo, STATUS, json.dumps(RECORD))
    write(repo, EVENTS, GOOD.replace(b'"001-a"', b'"002-b"'))
    write(repo, CONFIG, "{}")
    write(repo, ".factory/001-a/worktree/.factory/002-b/status.json", json.dumps(RECORD))
    write(repo, ".factory/001-a/spec.md", "x")
    write(repo, ".factory/Upper/status.json", "x")
    folders: dict[int, str] = {}
    opened, listed = set(), []
    real_open, real_list = os.open, os.listdir

    def record_open(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real_open(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        opened.add(folders[fd])
        assert flags & os.O_NOFOLLOW or path == "."
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        return fd

    def record_list(fd: int) -> list[str]:
        listed.append(folders[fd])
        return real_list(fd)

    monkeypatch.setattr(os, "open", record_open)
    monkeypatch.setattr(os, "listdir", record_list)
    found = reader.records(str(repo))
    monkeypatch.undo()
    root = f"{repo}/"
    assert {path.removeprefix(root) for path in opened if path.startswith(root)} == {
        ".factory", EVENTS, TASK, STATUS,
    }  # fmt: skip
    assert listed == [f"{repo}/.factory"]
    assert found == Records(
        {"001-a": VALID}, EventLog([EVENT._replace(task="002-b")], 0, 0, 0, False)
    )


# AC-2, AC-3, AC-14


@pytest.mark.parametrize("name", [STATUS, EVENTS])
@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("outside", "link"),
        ("inside", "link"),
        ("broken", "link"),
        ("loop", "link"),
        ("device", "link"),
        ("folder", "not_file"),
        ("fifo", "not_file"),
        ("socket", "not_file"),
    ],
)
def test_only_regular_files_are_read(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, kind: str, reason: str
) -> None:
    write(repo, ".factory/002-b/status.json", json.dumps({**RECORD, "id": "002-b"}))
    write(repo, STATUS, json.dumps(RECORD))
    write(repo, EVENTS, GOOD)
    file = repo / name
    file.unlink()
    content = json.dumps(RECORD) if name == STATUS else GOOD
    if kind == "folder":
        file.mkdir()
    elif kind == "fifo":
        os.mkfifo(file)
    elif kind == "socket":
        monkeypatch.chdir(file.parent)  # the full path is too long for a socket
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(file.name)
    else:
        targets = {
            "outside": write(tmp_path, "outside.json", content),
            "inside": write(repo, "inside.json", content),
            "broken": tmp_path / "nothing",
            "loop": file,
            "device": Path("/dev/zero"),
        }
        file.symlink_to(targets[kind])
    problem = Problem(name, reason)
    log = EventLog([EVENT], 0, 0, 0, False)
    assert everything(repo) == Records(
        {
            "001-a": problem if name == STATUS else VALID,
            "002-b": VALID._replace(id="002-b"),
        },
        problem if name == EVENTS else log,
    )


@pytest.mark.parametrize("inside", [False, True])
def test_links_to_folders(repo: Path, tmp_path: Path, inside: bool) -> None:
    real = (repo if inside else tmp_path) / "real"
    write(real, "001-a/status.json", json.dumps(RECORD))
    write(real, "events.jsonl", GOOD)
    (repo / ".factory").symlink_to(real)
    assert reader.records(str(repo)) == Problem(".factory", "link")
    assert reader.task(str(repo), "001-a") == Problem(".factory", "link")
    (repo / ".factory").unlink()
    (repo / ".factory").mkdir()
    (repo / TASK).symlink_to(real / "001-a")
    assert task(repo) == Problem(TASK, "link")


@pytest.mark.parametrize(
    "task_id", ["", ".", "..", "../x", "a/b", "/", "/etc", "-a", "A", "a_b", "é", "001-a\n", "a\0"]
)
def test_invalid_ids(repo: Path, monkeypatch: pytest.MonkeyPatch, task_id: str) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("something was opened")

    monkeypatch.setattr(os, "open", forbidden)
    assert reader.task(str(repo), task_id) == Problem(None, "invalid_id")


def test_one_task_that_is_not_a_folder(repo: Path) -> None:
    write(repo, TASK, "x")
    assert reader.task(str(repo), "001-a") == Problem(TASK, "not_folder")
    assert reader.task(str(repo), "a" * 5000) == Problem(f".factory/{'a' * 5000}", "unreadable")


def test_size_limits(repo: Path) -> None:
    content = json.dumps(RECORD)
    assert status(repo, content.ljust(MIB)) == VALID
    assert status(repo, content.ljust(MIB + 1)) == Problem(STATUS, "too_large")
    log = EventLog([EVENT], 0, 0, 0, False)
    assert events(repo, GOOD.ljust(10 * MIB)) == log
    assert events(repo, GOOD.ljust(10 * MIB + 1)) == Problem(EVENTS, "too_large")


@not_root
@pytest.mark.parametrize(
    ("name", "mode"), [(STATUS, 0), (EVENTS, 0), (TASK, 0), (TASK, 0o400), (TASK, 0o100)]
)
def test_without_permission(repo: Path, name: str, mode: int) -> None:
    write(repo, STATUS, json.dumps(RECORD))
    write(repo, EVENTS, GOOD)
    write(repo, ".factory/002-b/status.json", json.dumps({**RECORD, "id": "002-b"}))
    (repo / name).chmod(mode)
    try:
        found = everything(repo)
        one = reader.task(str(repo), "001-a")
    finally:
        (repo / name).chmod(0o700)
    problem = Problem(name, "unreadable")
    log = EventLog([EVENT], 0, 0, 0, False)
    first = VALID if name == EVENTS or mode == 0o100 else problem
    assert found.tasks == {"001-a": first, "002-b": VALID._replace(id="002-b")}
    assert found.events == (problem if name == EVENTS else log)
    assert one == first


def test_a_read_that_fails(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(repo, STATUS, json.dumps(RECORD))
    write(repo, EVENTS, GOOD)

    def broken(fd: int) -> None:
        raise OSError(5, "s3cret")

    monkeypatch.setattr(os, "fstat", broken)
    found = reader.records(str(repo))
    monkeypatch.undo()
    assert found == Records({"001-a": Problem(STATUS, "unreadable")}, Problem(EVENTS, "unreadable"))


# AC-4


def test_missing(repo: Path) -> None:
    assert reader.records(str(repo)) == Records({}, "missing")
    assert reader.task(str(repo), "001-a") == "missing"
    (repo / ".factory").mkdir()
    assert reader.records(str(repo)) == Records({}, "missing")
    assert reader.task(str(repo), "001-a") == "missing"
    (repo / TASK).mkdir()
    assert everything(repo) == Records({"001-a": "missing"}, "missing")
    assert task(repo) == "missing"


INVALID: list[str | bytes] = [
    " \n",
    "{",
    json.dumps(RECORD)[:-1],
    json.dumps(RECORD) + "x",
    "[]",
    "null",
    "1",
    '"text"',
    '{"version": 2, "x": NaN}',
    '{"version": 2, "x": -Infinity}',
    b'{"version": 2, "x": "\xff"}',
    json.dumps(RECORD).encode("utf-16"),
    '{"version": 2, "x": ' + DEEP,
    '{"version": ' + "2" * 5000 + "}",
]


@pytest.mark.parametrize("content", INVALID)
def test_invalid_status_files(repo: Path, content: str | bytes) -> None:
    assert status(repo, content) == Problem(STATUS, "invalid")


def test_an_empty_status_file(repo: Path) -> None:
    assert status(repo, "") == Problem(STATUS, "empty")


# AC-4, AC-5, AC-6, AC-12


def line(**changes: object) -> bytes:
    return json.dumps({**LINE, **changes}).encode()


@pytest.mark.parametrize("content", [b"", b"\n", b" \n\t\r\n\n", b"  "])
def test_no_events(repo: Path, content: bytes) -> None:
    assert events(repo, content) == NO_EVENTS


@pytest.mark.parametrize(
    ("content", "counts"),
    [
        (b"{", (1, 0, 0)),
        (b"\xff", (1, 0, 0)),
        (b'{"version": 2, "x": NaN}', (1, 0, 0)),
        (DEEP.encode(), (1, 0, 0)),
        (b'{"version": ' + b"2" * 5000 + b"}", (1, 0, 0)),
        (b"[1]", (1, 0, 0)),
        (b"null", (1, 0, 0)),
        (b"\x0b", (1, 0, 0)),
        (line(version=2), (0, 1, 0)),
        (b'{"version": 0}', (0, 1, 0)),
        (b"{}", (0, 0, 1)),
        (line(version=1.0), (0, 0, 1)),
        (line(version=True), (0, 0, 1)),
        (line(actor="robot"), (0, 0, 1)),
    ],
)
def test_skipped_lines(repo: Path, content: bytes, counts: tuple[int, int, int]) -> None:
    kept = EventLog([EVENT, EVENT], *counts, False)
    assert events(repo, GOOD + b"\n\n" + content + b"\r\n" + GOOD + b"\n") == kept
    assert events(repo, GOOD + b"\n" + content + b"\n" + GOOD) == kept
    # The same line at the end, with no newline
    last = events(repo, GOOD + b"\n" + GOOD + b"\n" + content)
    parses = content in (b"[1]", b"null") or not counts[0]
    assert last == (kept if parses else EventLog([EVENT, EVENT], 0, 0, 0, True))


def test_counts_order_and_duplicates(repo: Path) -> None:
    lines = [
        line(result="b"),
        b"x",
        line(result="a"),
        b"x",
        b"{}",
        line(version=2),
        line(result="b"),
    ]
    found = events(repo, b"\n".join([*lines, b'{"ver']))
    assert found == EventLog([EVENT._replace(result=r) for r in "bab"], 2, 1, 1, True)


# AC-5, AC-7, AC-8, AC-9, AC-10, AC-11

BAD_VERSIONS = ["1", 1.0, True, None, [1]]


@pytest.mark.parametrize("version", [2, 0, -1])
def test_unsupported_versions(repo: Path, version: int) -> None:
    assert status(repo, {**RECORD, "version": version}) == Problem(STATUS, "unsupported_version")
    assert status(repo, {"version": version, "id": 7}) == Problem(STATUS, "unsupported_version")


@pytest.mark.parametrize("version", BAD_VERSIONS)
def test_versions_that_are_not_integers(repo: Path, version: object) -> None:
    assert status(repo, {**RECORD, "version": version}) == unexpected("version")


def test_no_fields(repo: Path) -> None:
    assert status(repo, "{}") == unexpected("version")
    assert status(repo, '{"version": 1}') == unexpected("id")


def test_a_valid_status(repo: Path) -> None:
    found = status(repo, RECORD)
    assert found == VALID
    assert isinstance(found, Status) and type(found.checks[0]) is Check
    assert type(found.verdicts["code"]) is Verdict


def test_the_first_wrong_field_is_named(repo: Path) -> None:
    fields = list(RECORD)
    assert fields == list(Status._fields)
    for number, field in enumerate(fields):
        wrong = {**RECORD, **dict.fromkeys(fields[number:], 1.5)}
        assert status(repo, dict(reversed(wrong.items()))) == unexpected(field)
        missing = {name: RECORD[name] for name in fields if name != field}
        assert status(repo, missing) == unexpected(field)


ACCEPTED: list[tuple[str, list[Any]]] = [
    (
        "state",
        [
            "awaiting_approval", "approved", "building", "checking", "checks_failed", "reviewing",
            "waiting_for_ci", "would_merge", "needs_human", "merged",
        ],
    ),
    ("risk", ["low", "high", None]),
    ("round", [0, 10**30]),
    ("branch", [None, "", "\0", "😀"]),
    ("commit", [None, ""]),
    ("checks", [[]]),
    ("verdicts", [{}]),
    ("changed_lines", [None, 0]),
    ("reasons", [[], ["", "a"]]),
    ("ci", [None, ""]),
    ("pr", [None, "javascript:x"]),
    ("updated", ["", "not a date"]),
]  # fmt: skip


@pytest.mark.parametrize(("field", "values"), ACCEPTED)
def test_accepted_values(repo: Path, field: str, values: list[Any]) -> None:
    for value in values:
        assert status(repo, {**RECORD, field: value}) == VALID._replace(**{field: value})


NOT_TEXT: list[Any] = [1, True, [], {}, SURROGATE]
NOT_COUNTS: list[Any] = [-1, 1.0, True, False, "1", [], {}]
NOT_CHECKS: list[Any] = [
    1,
    {},
    {"name": "a"},
    {"exit_code": 0},
    *({"name": name, "exit_code": 0} for name in [None, *NOT_TEXT]),
    *({"name": "a", "exit_code": code} for code in [None, 0.0, False, "0"]),
]
NOT_VERDICTS: list[Any] = [
    1,
    None,
    [],
    {},
    {"verdict": "pass", "blocking": 0},
    *({"verdict": v, "blocking": 0, "advisory": 0} for v in ["PASS", None, [], {}]),
    *({"verdict": "pass", "blocking": n, "advisory": 0} for n in [None, *NOT_COUNTS]),
    *({"verdict": "pass", "blocking": 0, "advisory": n} for n in [None, *NOT_COUNTS]),
]
REFUSED: list[tuple[str, list[Any]]] = [
    ("id", [None, "001-b", "001-A", "", *NOT_TEXT]),
    ("state", [None, "", "Merged", "s3cret", *NOT_TEXT]),
    ("risk", ["medium", "", 0, *NOT_TEXT]),
    ("round", [None, *NOT_COUNTS]),
    ("branch", NOT_TEXT),
    ("commit", NOT_TEXT),
    ("checks", [None, {}, "", 1, *([check] for check in NOT_CHECKS)]),
    (
        "verdicts",
        [
            None, [], "", 1, *({"s3cret": verdict} for verdict in NOT_VERDICTS),
            {SURROGATE: {"verdict": "pass", "blocking": 0, "advisory": 0}},
        ],
    ),
    ("changed_lines", NOT_COUNTS),
    ("reasons", [None, {}, "text", 1, [None], *(["a", value] for value in NOT_TEXT)]),
    ("ci", NOT_TEXT),
    ("pr", NOT_TEXT),
    ("updated", [None, *NOT_TEXT]),
]  # fmt: skip


@pytest.mark.parametrize(("field", "values"), REFUSED)
def test_refused_values(repo: Path, field: str, values: list[Any]) -> None:
    for value in values:
        assert status(repo, {**RECORD, field: value}) == unexpected(field), value


def test_extra_fields_are_ignored(repo: Path) -> None:
    extra = {"extra": [SURROGATE, {SURROGATE: 1.5}]}
    record = {
        **RECORD,
        **extra,
        "checks": [{**RECORD["checks"][0], **extra}],
        "verdicts": {"code": {**RECORD["verdicts"]["code"], **extra}},
    }
    assert status(repo, record) == VALID
    assert events(repo, line(**extra)) == EventLog([EVENT], 0, 0, 0, False)


# AC-11, AC-13


def test_event_fields(repo: Path) -> None:
    assert [*LINE, "merged_at"] == list(Event._fields)
    accepted: dict[str, list[Any]] = {
        "time": ["", "not a date"],
        "task": ["", "../../x"],
        "actor": [
            "person", "session", "spec-writer", "security", "code", "ux", "approver", "checks",
            "gate", "publish",
        ],
        "model": [None, ""],
        "commit": [None, ""],
        "action": [
            "spec_written", "approval", "build_started", "checks_started", "checks_finished",
            "verdict", "gate", "pull_request", "ci", "merge", "outcome",
        ],
        "result": [""],
    }  # fmt: skip
    for field, values in accepted.items():
        found = events(repo, b"\n".join(line(**{field: value}) for value in values))
        kept = [EVENT._replace(**{field: value}) for value in values]
        assert found == EventLog(kept, 0, 0, 0, False)
        refused = [*NOT_TEXT, 1.5, *([] if None in values else [None])]
        if field in ("actor", "action"):
            refused += ["", "Person", "unknown"]
        lines = [line(**{field: value}) for value in refused]
        lines.append(json.dumps({name: LINE[name] for name in LINE if name != field}).encode())
        assert events(repo, b"\n".join(lines)) == EventLog([], 0, 0, len(lines), False)


# AC-14


def test_which_entries_are_tasks(repo: Path, tmp_path: Path) -> None:
    write(repo, STATUS, json.dumps(RECORD))
    write(repo, ".factory/002-b/status.json", "{")
    (repo / ".factory/003-c").mkdir()
    (repo / ".factory/004-d").symlink_to(tmp_path / "nothing")
    (repo / ".factory/005-e").symlink_to(tmp_path)
    for name in ("Upper", "-a", "a_b", "a.b", ".hidden", "é", "001-b\n"):
        write(repo, f".factory/{name}/status.json", json.dumps(RECORD))
    write(repo, ".factory/regular-file", "x")
    os.mkfifo(repo / ".factory/fifo")
    (repo / ".factory/Link").symlink_to(tmp_path)
    write(repo, EVENTS, GOOD)
    assert everything(repo) == Records(
        {
            "001-a": VALID,
            "002-b": Problem(".factory/002-b/status.json", "invalid"),
            "003-c": "missing",
            "004-d": Problem(".factory/004-d", "link"),
            "005-e": Problem(".factory/005-e", "link"),
        },
        EventLog([EVENT], 0, 0, 0, False),
    )


# AC-2, AC-15


@pytest.mark.parametrize("kind", ["gone", "file", "link", "parent link", "broken"])
def test_repo_not_found(tmp_path: Path, kind: str) -> None:
    repo = tmp_path / "code/repo"
    write(repo, STATUS, json.dumps(RECORD))
    moved = repo.parent if kind == "parent link" else repo
    moved.rename(tmp_path / "moved")
    if kind == "file":
        repo.write_text("")
    elif kind.endswith("link"):
        moved.symlink_to(tmp_path / "moved")
    elif kind == "broken":
        repo.symlink_to("nothing")
    assert reader.records(str(repo)) == Problem(".", "gone")
    assert reader.task(str(repo), "001-a") == Problem(".", "gone")


@pytest.mark.parametrize("kind", ["file", "fifo", "broken"])
def test_a_factory_folder_that_is_not_one(repo: Path, kind: str) -> None:
    folder = repo / ".factory"
    if kind == "file":
        folder.write_text("")
    elif kind == "fifo":
        os.mkfifo(folder)
    else:
        folder.symlink_to("nothing")
    reason = "link" if kind == "broken" else "not_folder"
    assert reader.records(str(repo)) == Problem(".factory", reason)


@not_root
@pytest.mark.parametrize(
    ("folder", "mode", "problem"),
    [
        ("..", 0, Problem(".", "unreadable")),
        (".", 0, Problem(".", "unreadable")),
        (".", 0o400, Problem(".", "unreadable")),
        (".", 0o100, None),
        (".factory", 0, Problem(".factory", "unreadable")),
        (".factory", 0o400, Problem(".factory", "unreadable")),
    ],
)
def test_folders_without_permission(
    tmp_path: Path, folder: str, mode: int, problem: Problem | None
) -> None:
    repo = tmp_path / "code/repo"
    write(repo, STATUS, json.dumps(RECORD))
    place = Path(os.path.normpath(repo / folder))
    place.chmod(mode)
    try:
        found = reader.records(str(repo)), reader.task(str(repo), "001-a")
    finally:
        place.chmod(0o700)
    whole = Records({"001-a": VALID}, "missing")
    assert found == ((problem, problem) if problem else (whole, VALID))


@not_root
def test_a_factory_folder_that_cannot_be_listed(repo: Path) -> None:
    write(repo, STATUS, json.dumps(RECORD))
    write(repo, EVENTS, GOOD)
    (repo / ".factory").chmod(0o100)
    try:
        found, one = reader.records(str(repo)), reader.task(str(repo), "001-a")
    finally:
        (repo / ".factory").chmod(0o700)
    log = EventLog([EVENT], 0, 0, 0, False)
    assert found == Records(Problem(".factory", "unreadable"), log)
    assert one == VALID


# AC-16, AC-17


def test_content_is_not_in_problems_or_logs(repo: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for content in (
        '{"version": 7654321, "s3cret": "s3cret"}',
        '{"version": "s3cret"}',
        json.dumps({**RECORD, "state": "s3cret"}),
        json.dumps({**RECORD, "verdicts": {"s3cret": "s3cret"}}),
        '{"s3cret": s3cret',
    ):
        shown = repr(status(repo, content)) + repr(events(repo, content.encode() + b"\n"))
        for hidden in ("s3cret", "7654321", "Expecting"):
            assert hidden not in shown + caplog.text


def test_every_call_reads_the_files_again(repo: Path) -> None:
    changes: list[tuple[Callable[[], object], object]] = [
        (lambda: None, VALID),
        (lambda: write(repo, STATUS, "{"), Problem(STATUS, "invalid")),
        (lambda: (repo / STATUS).unlink(), "missing"),
        (lambda: write(repo, STATUS, json.dumps(RECORD)), VALID),
    ]
    write(repo, STATUS, json.dumps(RECORD))
    for change, expected in changes:
        change()
        assert task(repo) == expected


def test_reading_changes_nothing_and_closes_files(
    repo: Path, data_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("a command was run")

    def snapshot() -> list[tuple]:
        files = [repo, *sorted(repo.rglob("*"))]
        return [(f, f.lstat().st_mode, f.lstat().st_mtime_ns, f.lstat().st_ctime_ns) for f in files]

    write(repo, EVENTS, "broken")
    write(repo, STATUS, json.dumps(RECORD))
    (repo / ".factory/002-b/status.json").mkdir(parents=True)
    os.mkfifo(write(repo, ".factory/003-c/x", "").with_name("status.json"))
    (repo / ".factory/004-d").symlink_to(repo)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    before, files = snapshot(), len(os.listdir("/dev/fd"))
    for path in (repo, repo / "nothing/below", repo / EVENTS):
        for name in ("001-a", "002-b", "003-c", "004-d", "005-e"):
            reader.records(str(path))
            reader.task(str(path), name)
    assert len(os.listdir("/dev/fd")) == files
    assert snapshot() == before
    assert not data_folder.exists()
