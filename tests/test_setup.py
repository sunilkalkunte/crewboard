"""The swfactory setup and file format of each repo. The numbers are those of the F04 spec."""

import html
import logging
import os
import re
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app import reader
from tests.test_access import new_client, sign_in
from tests.test_repos import add, make_repo, remove, rows, text
from tests.test_shell import OURS, Outline

CONFIG = "factory.config.json"
EVENTS = ".factory/events.jsonl"
STATUS = ".factory/001-a/status.json"
MIB = 1_048_576
UNKNOWN = "swfactory installed: unknown"
MISSING = (
    "Setup needed ledger-web has no swfactory setup Crewboard cannot show or control anything in "
    "this repository until swfactory is set up. Follow swfactory’s setup steps in the repository, "
    "then check again. Check again"
)
UNREADABLE = (
    "Setup needed ledger-web: factory.config.json cannot be read Fix the file in the repository, "
    "then check again. Check again"
)
GONE = (
    "Folder not found Crewboard cannot find this folder. Restore it, or remove the repository. "
    "Check again"
)
TOO_NEW = (
    "Update Crewboard This swfactory is newer than Crewboard supports Crewboard reads file format "
    "version 1. A file in this repository uses another version. Update Crewboard, then check "
    "again. Check again"
)
NOTE = "Some swfactory files could not be checked."
BOTH = f"{TOO_NEW} {NOTE}"
FINE = ""

not_root = pytest.mark.skipif(not os.geteuid(), reason="root may open everything")


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    """A registered repo with a readable config and no tasks."""
    repo = make_repo(tmp_path / "code/ledger-web")
    write(repo, CONFIG, "{}")
    assert add(client, repo).status_code == 303
    return repo


def write(repo: Path, name: str, content: str | bytes) -> Path:
    file = repo / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content.encode() if isinstance(content, str) else content)
    return file


def items(client: TestClient) -> list[str]:
    response = client.get("/projects")
    assert response.status_code == 200
    return re.findall(r"<li>.*?</li>", response.text.split("Repositories</h2>")[1], re.DOTALL)


def state(client: TestClient, repo: Path) -> str:
    """What the repo's row says below its name, path, installed version and Remove."""
    for item in items(client):
        shown = text(f"</header>{item}")
        start = f"{repo.name} {repo} {UNKNOWN} Remove"
        if shown.startswith(f"{start} ") or shown == start:
            return shown.removeprefix(start).strip()
    raise AssertionError("the repo is not listed")


# AC-1, AC-4, AC-5 and the UI table


def test_no_config(client: TestClient, repo: Path) -> None:
    (repo / CONFIG).unlink()
    assert state(client, repo) == MISSING


def test_no_problem(client: TestClient, repo: Path) -> None:
    write(repo, EVENTS, '{"version": 1}\n')
    write(repo, STATUS, '{"version": 1, "state": "merged"}')
    assert state(client, repo) == FINE
    [item] = items(client)
    assert "chip" not in item and "Check again" not in item and "<h3" not in item
    assert f'<span class="mono repo-path">{UNKNOWN}</span>' in item


@pytest.mark.parametrize(
    ("break_it", "chip", "heading", "button"),
    [
        (lambda repo: (repo / CONFIG).unlink(), ("need", "Setup needed"), True, "btn primary"),
        (lambda repo: write(repo, CONFIG, ""), ("need", "Setup needed"), True, "btn primary"),
        (lambda repo: repo.rename(f"{repo}-2"), ("bad", "Folder not found"), False, "btn"),
        (
            lambda repo: write(repo, EVENTS, '{"version": 2}'),
            ("bad", "Update Crewboard"),
            True,
            "btn",
        ),
    ],
)
def test_the_markup_of_each_state(
    client: TestClient,
    repo: Path,
    break_it: Callable[[Path], object],
    chip: tuple[str, str],
    heading: bool,
    button: str,
) -> None:
    break_it(repo)
    [item] = items(client)
    found = Outline(item).found
    assert [
        (attrs["class"], shown)
        for _, attrs, shown in found
        if (attrs.get("class") or "").startswith("chip")
    ] == [(f"chip {chip[0]}", chip[1])]
    assert [tag for tag, *_ in found if re.fullmatch(r"h\d", tag)] == ["h3"] * heading
    link = next(attrs for tag, attrs, shown in found if tag == "a" and shown == "Check again")
    assert link == {
        "class": button,
        "href": "/projects",
        "aria-label": f"Check again: ledger-web, {repo}",
    }
    assert not re.search(r"<script|<button|<form|\sstyle=|\son\w+=", item)


def test_long_names_wrap() -> None:
    assert OURS[".state"]["overflow-wrap"] == "anywhere"
    assert OURS[".state"]["box-sizing"] == "border-box"


# AC-2


def test_every_load_reads_the_files_again(
    client: TestClient, repo: Path, tmp_path: Path, data_folder: Path
) -> None:
    before = rows(data_folder, "SELECT * FROM actions")
    (repo / CONFIG).unlink()
    assert state(client, repo) == MISSING
    write(repo, CONFIG, "{")
    assert state(client, repo) == UNREADABLE
    write(repo, CONFIG, "{}")
    assert state(client, repo) == FINE
    write(repo, STATUS, '{"version": 2}')
    assert state(client, repo) == TOO_NEW
    write(repo, STATUS, '{"version": 1}')
    assert state(client, repo) == FINE
    repo.rename(tmp_path / "away")
    assert state(client, repo) == GONE
    (tmp_path / "away").rename(repo)
    assert state(client, repo) == FINE
    assert rows(data_folder, "SELECT * FROM actions") == before


# AC-3, AC-7, AC-9, AC-15

DEEP = "[" * 200_000
CONTENTS = [
    ('{"version": 1}', FINE),
    ('{"version": 1, "x": "\u2028 \\ud800"}', FINE),
    ('{"version": 2}', TOO_NEW),
    ('{"version": 0}', TOO_NEW),
    ('{"version": -1}', TOO_NEW),
    ('{"version": 2, "state": ["unknown"]}', TOO_NEW),
    ('{"version": "1"}', NOTE),
    ('{"version": "2"}', NOTE),
    ('{"version": 1.0}', NOTE),
    ('{"version": 2.0}', NOTE),
    ('{"version": true}', NOTE),
    ('{"version": null}', NOTE),
    ('{"version": [2]}', NOTE),
    ('{"other": 2}', NOTE),
    ('{"version": 1', NOTE),
    ('{"version": 2', NOTE),
    ('{"version": 2} x', NOTE),
    ('{"version": 2, "x": NaN}', NOTE),
    ('{"version": 2, "x": -Infinity}', NOTE),
    ('[{"version": 2}]', NOTE),
    ("2", NOTE),
    ("null", NOTE),
    (b'{"version": 2, "x": "\xff"}', NOTE),
    ('{"version": 2}'.encode("utf-16"), NOTE),
    (b"\x00\x01\xfe\xff", NOTE),
    ('{"version": 2, "x": ' + DEEP, NOTE),
    ('{"version": ' + "2" * 5000 + "}", NOTE),
]


@pytest.mark.parametrize("name", [EVENTS, STATUS])
@pytest.mark.parametrize(("content", "expected"), CONTENTS)
def test_versions(
    client: TestClient, repo: Path, name: str, content: str | bytes, expected: str
) -> None:
    write(repo, name, content)
    assert state(client, repo) == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", FINE),
        (b"\n", FINE),
        (b'\n  \n\t\r\n{"version": 1}\r\n\n', FINE),
        (b'{"version": 1}\n{"version": 1}', FINE),
        (b'{"version": 1}\n{"vers', NOTE),
        (b'{"version": 1}\n{"version": 2}\n{"version": 1}\n', TOO_NEW),
        (b'{"version": 1}\n{"version": 2}', TOO_NEW),
        (b'{"version": 2}\nbroken\n', BOTH),
        (b'broken\n\xff\n{}\n{"version": 2}\n', BOTH),
        (b"broken\nbroken\n", NOTE),
    ],
)
def test_event_lines(client: TestClient, repo: Path, content: bytes, expected: str) -> None:
    write(repo, EVENTS, content)
    assert state(client, repo) == expected


def test_an_empty_status_file(client: TestClient, repo: Path) -> None:
    write(repo, STATUS, "")
    assert state(client, repo) == NOTE


def test_every_task_is_checked(client: TestClient, repo: Path) -> None:
    write(repo, EVENTS, '{"version": 1}\n')
    for number in range(5):
        write(repo, f".factory/00{number}-task/status.json", '{"version": 1}')
    write(repo, ".factory/002-task/status.json", '{"version": 3}')
    assert state(client, repo) == TOO_NEW
    write(repo, ".factory/004-task/status.json", "{")
    write(repo, ".factory/003-task/status.json", "{")
    assert state(client, repo) == BOTH


# AC-6, AC-15


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("{}", FINE),
        ('{"commands": 7, "version": 2}', FINE),
        ("", UNREADABLE),
        (" \n", UNREADABLE),
        ("{", UNREADABLE),
        ("{'a': 1}", UNREADABLE),
        ("[]", UNREADABLE),
        ("null", UNREADABLE),
        ('"text"', UNREADABLE),
        ('{"a": NaN}', UNREADABLE),
        (b'{"a": "\xff"}', UNREADABLE),
        ("{}".encode("utf-16"), UNREADABLE),
        ("{}".encode("utf-32"), UNREADABLE),
        ('{"a": ' + DEEP, UNREADABLE),
        ('{"a": ' + "9" * 5000 + "}", UNREADABLE),
    ],
)
def test_configs(client: TestClient, repo: Path, content: str | bytes, expected: str) -> None:
    write(repo, CONFIG, content)
    assert state(client, repo) == expected


# AC-6, AC-8, AC-12, AC-15


@pytest.mark.parametrize(
    ("name", "limit", "content", "refused"),
    [
        (CONFIG, MIB, "{}", UNREADABLE),
        (STATUS, MIB, '{"version": 2}', NOTE),
        (EVENTS, 10 * MIB, '{"version": 2}', NOTE),
    ],
)
def test_size_limits(
    client: TestClient, repo: Path, name: str, limit: int, content: str, refused: str
) -> None:
    write(repo, name, content.ljust(limit))
    assert state(client, repo) == (FINE if name == CONFIG else TOO_NEW)
    write(repo, name, content.ljust(limit + 1))
    assert state(client, repo) == refused


@pytest.mark.parametrize("name", [CONFIG, STATUS, EVENTS])
@pytest.mark.parametrize("kind", ["outside", "inside", "broken", "loop", "folder", "fifo", "device"])
def test_only_regular_files_are_read(
    client: TestClient, repo: Path, tmp_path: Path, name: str, kind: str
) -> None:
    file = write(repo, name, "")
    file.unlink()
    # Were one of these read, the repo would look fine or too new.
    content = "{}" if name == CONFIG else '{"version": 2}'
    if kind == "folder":
        file.mkdir()
    elif kind == "fifo":
        os.mkfifo(file)
    else:
        targets = {
            "outside": write(tmp_path, "outside.json", content),
            "inside": write(repo, "inside.json", content),
            "broken": tmp_path / "nothing",
            "loop": file,
            "device": Path("/dev/zero"),
        }
        file.symlink_to(targets[kind])
    assert state(client, repo) == (UNREADABLE if name == CONFIG else NOTE)


@not_root
@pytest.mark.parametrize("name", [CONFIG, STATUS, EVENTS])
def test_files_without_permission(client: TestClient, repo: Path, name: str) -> None:
    write(repo, name, '{"version": 2}').chmod(0)
    assert state(client, repo) == (UNREADABLE if name == CONFIG else NOTE)


# AC-10, AC-11, AC-12


def test_nothing_built_yet(client: TestClient, repo: Path) -> None:
    (repo / ".factory").mkdir()
    assert state(client, repo) == FINE
    (repo / ".factory/001-a").mkdir()
    assert state(client, repo) == FINE


@pytest.mark.parametrize("inside", [False, True])
def test_links_to_folders(client: TestClient, repo: Path, tmp_path: Path, inside: bool) -> None:
    real = (repo if inside else tmp_path) / "real"
    write(real, "001-a/status.json", '{"version": 2}')
    (repo / ".factory").symlink_to(real)
    assert state(client, repo) == NOTE
    (repo / ".factory").unlink()
    (repo / ".factory").mkdir()
    (repo / ".factory/001-a").symlink_to(real / "001-a")
    assert state(client, repo) == NOTE


@pytest.mark.parametrize("kind", ["file", "fifo", "broken"])
def test_a_factory_folder_that_is_not_one(client: TestClient, repo: Path, kind: str) -> None:
    folder = repo / ".factory"
    if kind == "file":
        folder.write_text("")
    elif kind == "fifo":
        os.mkfifo(folder)
    else:
        folder.symlink_to("nothing")
    assert state(client, repo) == NOTE


@not_root
@pytest.mark.parametrize(
    ("folder", "mode", "expected"),
    [
        (".factory", 0, NOTE),
        (".factory", 0o400, NOTE),
        (".factory", 0o100, BOTH),  # not listed, but the event log can still be opened
        (".factory/001-a", 0, BOTH),
        (".factory/001-a", 0o100, TOO_NEW),  # never listed, so this is enough
    ],
)
def test_folders_without_permission(
    client: TestClient, repo: Path, folder: str, mode: int, expected: str
) -> None:
    write(repo, EVENTS, '{"version": 2}')
    write(repo, STATUS, '{"version": 1}')
    (repo / folder).chmod(mode)
    try:
        assert state(client, repo) == expected
    finally:
        (repo / folder).chmod(0o700)


def test_other_entries_are_ignored(client: TestClient, repo: Path, tmp_path: Path) -> None:
    for name in ("Upper", "-a", "a_b", "a.b", ".hidden", "é", "001-b\n", "001-a/worktree/.factory/x"):
        write(repo, f".factory/{name}/status.json", '{"version": 2}')
    for name in (".lock", "regular-file"):
        write(repo, f".factory/{name}", "broken")
    (repo / ".factory/Link").symlink_to(tmp_path)
    assert state(client, repo) == FINE


def test_what_is_opened(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (EVENTS, STATUS, ".factory/001-a/worktree/.factory/002-b/status.json"):
        write(repo, name, '{"version": 1}')
    for name in ("spec.md", "result.json", "run.json", "approval.json", "round-1/diff.patch"):
        write(repo, f".factory/001-a/{name}", "x")
    write(repo, ".factory/.lock", "x")
    folders: dict[int, str] = {}
    opened, listed = set(), []
    real_open, real_list = os.open, os.listdir

    def record_open(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real_open(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        opened.add(folders[fd])
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        return fd

    def record_list(fd: int) -> list[str]:
        listed.append(folders[fd])
        return real_list(fd)

    monkeypatch.setattr(os, "open", record_open)
    monkeypatch.setattr(os, "listdir", record_list)
    reader.check(str(repo))
    monkeypatch.undo()
    root = str(repo)
    assert {path.removeprefix(f"{root}/") for path in opened if path.startswith(f"{root}/")} == {
        CONFIG, ".factory", EVENTS, ".factory/001-a", STATUS,
    }  # fmt: skip
    assert listed == [f"{root}/.factory"]


def test_files_are_closed(repo: Path) -> None:
    write(repo, EVENTS, "broken")
    write(repo, STATUS, '{"version": 1}')
    (repo / ".factory/002-b/status.json").mkdir(parents=True)
    os.mkfifo(write(repo, ".factory/003-c/x", "").with_name("status.json"))
    before = len(os.listdir("/dev/fd"))
    for path in (repo, repo / "nothing/below", repo / CONFIG):
        for _ in range(5):
            reader.check(str(path))
    assert len(os.listdir("/dev/fd")) == before


# AC-13, AC-14


@pytest.mark.parametrize("kind", ["gone", "parent gone", "file", "link", "parent link", "broken"])
def test_folder_not_found(client: TestClient, repo: Path, tmp_path: Path, kind: str) -> None:
    write(repo, EVENTS, '{"version": 2}\nbroken')
    parent = kind.startswith("parent")
    moved = repo.parent if parent else repo
    moved.rename(tmp_path / "moved")
    if kind == "file":
        repo.write_text("")
    elif kind.endswith("link"):
        moved.symlink_to(tmp_path / "moved")
    elif kind == "broken":
        repo.symlink_to(tmp_path / "nothing")
    assert state(client, repo) == GONE


@not_root
@pytest.mark.parametrize("parent", [False, True])
def test_a_folder_without_permission(client: TestClient, repo: Path, parent: bool) -> None:
    write(repo, EVENTS, '{"version": 2}')
    folder = repo.parent if parent else repo
    folder.chmod(0)
    try:
        assert state(client, repo) == UNREADABLE
        folder.chmod(0o100)  # enough to reach the files, which is all that is needed
        assert state(client, repo) == TOO_NEW
    finally:
        folder.chmod(0o700)


def test_setup_needed_comes_first(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(repo, EVENTS, '{"version": 2}\nbroken')

    def forbidden(*args: object) -> None:
        raise AssertionError("the files were read")

    monkeypatch.setattr(reader, "versions", forbidden)
    (repo / CONFIG).write_text("")
    assert state(client, repo) == UNREADABLE
    (repo / CONFIG).unlink()
    assert state(client, repo) == MISSING


def test_a_repo_at_the_root() -> None:
    assert reader.check("/").state == "missing"


# AC-15


def test_repos_do_not_affect_each_other(
    client: TestClient, repo: Path, tmp_path: Path, data_folder: Path
) -> None:
    write(repo, CONFIG, '{"a": ' + DEEP)
    names = ["fine", "gone", "missing", "new", "note"]
    others = {name: make_repo(tmp_path / name) for name in names}
    for other in others.values():
        write(other, CONFIG, "{}")
        add(client, other)
    others["gone"].rename(tmp_path / "away")
    (others["missing"] / CONFIG).unlink()
    write(others["new"], EVENTS, '{"version": 2}')
    os.mkfifo(write(others["note"], ".factory/x", "").with_name("events.jsonl"))
    assert state(client, repo) == UNREADABLE
    assert {name: state(client, other) for name, other in others.items()} == {
        "fine": FINE,
        "gone": GONE,
        "missing": MISSING.replace("ledger-web", "missing"),
        "new": TOO_NEW,
        "note": NOTE,
    }
    assert client.get("/projects").text.count(">Remove</a>") == 6
    for repo_id in range(1, 7):
        assert client.get(f"/projects/{repo_id}/remove").status_code == 200
        assert remove(client, repo_id).status_code == 303
    assert rows(data_folder, "SELECT * FROM repos") == []


# AC-16, AC-17


def test_repo_content_is_not_shown_logged_or_stored(
    client: TestClient, repo: Path, data_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    write(repo, EVENTS, '{"version": 7654321, "x": "s3cret"}\ns3cret\n')
    write(repo, STATUS, '{"version": "s3cret"}')
    assert state(client, repo) == BOTH
    page = client.get("/projects").text
    write(repo, CONFIG, '{"s3cret": s3cret')
    page += client.get("/projects").text
    stored = b"".join(file.read_bytes() for file in data_folder.iterdir())
    for place in (page, caplog.text, stored.decode("latin-1")):
        assert "s3cret" not in place and "7654321" not in place
    assert "Expecting" not in page + caplog.text


def test_names_are_escaped_in_the_states(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "<img src=x>\"&'")
    add(client, repo)
    for content in (None, "broken"):
        if content:
            write(repo, CONFIG, content)
        page = client.get("/projects").text
        assert "<img" not in page
        assert f'aria-label="Check again: {escape(repo.name)}, {escape(repo)}"' in page
        heading = re.search(r"<h3>(.*?)</h3>", page)
        assert heading and html.unescape(heading[1]).startswith(repo.name)


def test_checking_changes_nothing(
    client: TestClient, repo: Path, data_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("a command was run")

    def snapshot() -> list[tuple]:
        files = [repo, *sorted(repo.rglob("*"))]
        return [(f, f.lstat().st_mode, f.lstat().st_mtime_ns, f.lstat().st_ctime_ns) for f in files]

    write(repo, EVENTS, '{"version": 2}\nbroken')
    write(repo, STATUS, '{"version": 1}')
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    before, stored = snapshot(), (data_folder / "crewboard.db").read_bytes()
    assert state(client, repo) == BOTH
    assert snapshot() == before
    assert (data_folder / "crewboard.db").read_bytes() == stored
