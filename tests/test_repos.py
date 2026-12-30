"""Registering and removing repositories. The numbers are those of the F03 spec."""

import html
import os
import re
import sqlite3
import stat
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from app.store import Store
from tests.test_access import BASE, FOREIGN, csrf, new_client, sign_in

NOT_BUILT = "This screen is not built yet."
PANEL = "Add your first repository"
NOTHING = "Enter the path to a repository."
RELATIVE = "Enter a full path, starting with / or ~."
NO_FOLDER = "There is no folder at this path."
NOT_GIT = "This folder is not a Git repository."
DUPLICATE = "This repository is already registered."
DATA = "This repository contains Crewboard's own data folder, so it cannot be added."
CLOSED = "Crewboard cannot open this path."


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "code/ledger-web")


def make_repo(folder: Path) -> Path:
    (folder / ".git").mkdir(parents=True)
    return folder.resolve()


def add(client: TestClient, path: object, **headers: str):
    data = {"csrf": csrf(client, "/projects/add"), "path": str(path)}
    return client.post("/projects/add", data=data, headers=headers)


def remove(client: TestClient, repo_id: object):
    data = {"csrf": csrf(client, "/")}
    return client.post(f"/projects/{repo_id}/remove", data=data)


def rows(data_folder: Path, query: str) -> list[tuple]:
    db = sqlite3.connect(data_folder / "crewboard.db")
    try:
        return db.execute(query).fetchall()
    finally:
        db.close()


def paths(data_folder: Path) -> list[str]:
    return [path for (path,) in rows(data_folder, "SELECT path FROM repos ORDER BY id")]


def actions(data_folder: Path) -> list[tuple]:
    query = "SELECT person, action, repo_id, repo_name, repo_path, result FROM actions ORDER BY id"
    return rows(data_folder, query)


def text(page: str) -> str:
    return html.unescape(" ".join(re.sub(r"<[^>]*>", " ", page.split("</header>")[1]).split()))


def assert_refused(response, message: str, typed: str, data_folder: Path) -> None:
    assert response.status_code == 422
    page = response.text
    field = re.search(r'<input id="path"[^>]*>', page)
    assert field
    assert f'value="{escape(typed)}"' in field[0]
    assert 'aria-invalid="true" aria-describedby="path-error path-hint"' in field[0]
    error = re.search(r'<p role="alert" id="path-error"[^>]*>(.*?)</p>', page)
    assert error and html.unescape(error[1]) == f'<span class="chip bad">Not added</span>{message}'
    assert "location" not in response.headers
    assert actions(data_folder) == []


# AC-1


def test_first_run(client: TestClient, repo: Path) -> None:
    for path, screen in [("/", "Board"), ("/projects", "Projects")]:
        page = client.get(path).text
        assert text(page).startswith(
            f"{screen} {PANEL} Crewboard runs on your machine and works on a branch. It works "
            "through swfactory, which runs the agents and controls merging. "
            "Choose a local Git repository with swfactory set up "
            "Check its test command in factory.config.json "
            "Set the protected paths in factory.config.json "
            "Choose a repository"
        )
        assert '<a class="btn primary" href="/projects/add">Choose a repository</a>' in page
        assert f"<h2>{PANEL}</h2>" in page
        assert page.count("<li>") == 3 and "<ol>" in page
        assert NOT_BUILT not in page
    assert "Repositories + Add repository" in text(client.get("/projects").text)

    add(client, repo)
    for path in ("/", "/projects"):
        page = client.get(path).text
        assert PANEL not in page
        assert (NOT_BUILT in page) == (path == "/")

    remove(client, 1)
    for path in ("/", "/projects"):
        page = client.get(path).text
        assert PANEL in page and NOT_BUILT not in page


# AC-2


def test_add(client: TestClient, repo: Path, data_folder: Path) -> None:
    response = add(client, f"  {repo} ")
    assert (response.status_code, response.headers["location"]) == (303, "/projects")
    assert paths(data_folder) == [str(repo)]
    page = client.get("/projects").text
    assert f"Projects Repositories ledger-web {repo} Remove + Add repository" in text(page)
    assert '<strong class="repo-name">ledger-web</strong>' in page


def test_a_worktree_can_be_added(client: TestClient, tmp_path: Path, data_folder: Path) -> None:
    folder = tmp_path / "worktree"
    folder.mkdir()
    (folder / ".git").write_text("gitdir: /nowhere")
    (folder / ".git").chmod(0)  # it is not opened
    assert add(client, folder).status_code == 303
    assert paths(data_folder) == [str(folder.resolve())]


@pytest.mark.parametrize("typed", ["~", "~/", "~/code", "~//code"])
def test_the_home_folder(
    client: TestClient,
    tmp_path: Path,
    data_folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    typed: str,
) -> None:
    home = make_repo(tmp_path / "home")
    make_repo(home / "code")
    monkeypatch.setenv("HOME", str(home))
    assert add(client, typed).status_code == 303
    assert paths(data_folder) == [str(home / "code" if "code" in typed else home)]


# AC-3, AC-9


@pytest.mark.parametrize(
    ("typed", "message"),
    [
        ("", NOTHING),
        ("   ", NOTHING),
        ("code/ledger-web", RELATIVE),
        (".", RELATIVE),
        ("~root", RELATIVE),
        ("~root/code", RELATIVE),
        ("{tmp}/nothing", NO_FOLDER),
        ("{tmp}/file", NO_FOLDER),
        ("{tmp}/file/below", NO_FOLDER),
        ("{tmp}/dangling", NO_FOLDER),
        (" {tmp}/plain ", NOT_GIT),
        ("{tmp}/plain/<b>\"x\"&'", NO_FOLDER),
    ],
)
def test_refusals(
    client: TestClient, tmp_path: Path, data_folder: Path, typed: str, message: str
) -> None:
    (tmp_path / "file").write_text("")
    (tmp_path / "plain").mkdir()
    (tmp_path / "dangling").symlink_to(tmp_path / "gone")
    typed = typed.replace("{tmp}", str(tmp_path))
    assert_refused(add(client, typed), message, typed, data_folder)
    assert paths(data_folder) == []


def test_a_form_without_the_field(client: TestClient, data_folder: Path) -> None:
    response = client.post("/projects/add", data={"csrf": csrf(client, "/projects/add")})
    assert_refused(response, NOTHING, "", data_folder)


def test_the_add_form(client: TestClient) -> None:
    page = client.get("/projects/add").text
    assert re.search(r'<label for="path">[^<]+</label>', page)
    assert 'aria-invalid="false" aria-describedby="path-hint"' in page
    assert re.search(r'<p id="path-hint"[^>]*>[^<]*full path[^<]*~', page)
    assert 'role="alert"' not in page
    assert '<a class="btn" href="/projects">Cancel</a>' in page
    assert re.search(r'<a [^>]*href="/projects" aria-current="page">Projects</a>', page)


# AC-3, AC-7


@pytest.mark.parametrize("parent", [False, True])
@pytest.mark.parametrize("linked", [False, True])
def test_the_data_folder_cannot_be_in_a_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parent: bool, linked: bool
) -> None:
    home = make_repo(tmp_path / "home")
    folder = home / "deep/data" if parent else home
    monkeypatch.setenv("CREWBOARD_DATA_DIR", str(folder))
    if linked:
        (tmp_path / "link").symlink_to(folder)
        folder.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("CREWBOARD_DATA_DIR", str(tmp_path / "link"))
    with new_client() as client:
        sign_in(client)
        (tmp_path / "other").symlink_to(home)
        spellings = [home, f"{home}/", f"{home}/../home", tmp_path / "other"]
        if (tmp_path / "HOME").exists():
            spellings.append(tmp_path / "HOME")
        for typed in spellings:
            assert_refused(add(client, typed), DATA, str(typed), folder)
        assert paths(folder) == []
        if parent:
            assert add(client, make_repo(home / "deep/data-2")).status_code == 303


def test_the_same_folder_counts_as_registered(
    client: TestClient, tmp_path: Path, repo: Path, data_folder: Path
) -> None:
    (tmp_path / "link").symlink_to(repo)
    (tmp_path / "parent").symlink_to(repo.parent)
    assert add(client, tmp_path / "link").status_code == 303
    assert paths(data_folder) == [str(repo)]
    spellings = [repo, f"{repo}/", f"{repo}/../ledger-web", f"{repo}/.", tmp_path / "link"]
    spellings.append(tmp_path / "parent/ledger-web")
    if (repo.parent / "LEDGER-web").exists():
        spellings.append(repo.parent / "LEDGER-web")
    for typed in spellings:
        response = add(client, typed)
        assert response.status_code == 422
        assert DUPLICATE in response.text and f'value="{typed}"' in response.text
    assert paths(data_folder) == [str(repo)]
    assert len(actions(data_folder)) == 1


# AC-8


def test_paths_that_cannot_be_checked(
    client: TestClient, tmp_path: Path, data_folder: Path
) -> None:
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    make_repo(tmp_path / "locked/repo")
    typed = [f"{tmp_path}/loop", f"{tmp_path}/a\0b", f"{tmp_path}/{'x' * 300}"]
    if os.geteuid():
        typed += [f"{tmp_path}/locked", f"{tmp_path}/locked/repo"]
    (tmp_path / "locked").chmod(0)
    try:
        for path in typed:
            assert_refused(add(client, path), CLOSED, path, data_folder)
    finally:
        (tmp_path / "locked").chmod(0o700)
    assert paths(data_folder) == []


def test_text_that_is_not_unicode(client: TestClient, data_folder: Path) -> None:
    body = f"csrf={csrf(client, '/projects/add')}&path=/%ff%ed%a0%80"
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    assert client.post("/projects/add", content=body, headers=headers).status_code == 422
    assert paths(data_folder) == []


def test_input_over_the_form_limit(client: TestClient, data_folder: Path) -> None:
    response = add(client, "/" + "x" * 5000)
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")
    assert paths(data_folder) == []


# AC-4


def test_remove(client: TestClient, repo: Path, data_folder: Path) -> None:
    add(client, repo)
    link = re.search(r'<a [^>]*href="(/projects/1/remove)"[^>]*>Remove</a>', client.get("/projects").text)
    assert link and f'aria-label="Remove ledger-web, {repo}"' in link[0]
    page = client.get(link[1]).text
    assert "ledger-web" in text(page) and str(repo) in text(page)
    assert "No files are deleted" in text(page)
    assert '<a class="btn" href="/projects">Cancel</a>' in page
    assert re.search(r'<form[^>]* method="post" action="/projects/1/remove">\s*<input[^>]* name="csrf"', page)
    assert re.search(r'<a [^>]*href="/projects" aria-current="page">Projects</a>', page)
    assert paths(data_folder) == [str(repo)]

    response = remove(client, 1)
    assert (response.status_code, response.headers["location"]) == (303, "/projects")
    assert paths(data_folder) == []
    assert (repo / ".git").is_dir()


def test_a_repo_whose_folder_is_gone(
    client: TestClient, repo: Path, tmp_path: Path, data_folder: Path
) -> None:
    add(client, repo)
    repo.rename(tmp_path / "moved")
    assert str(repo) in client.get("/projects").text
    assert add(client, tmp_path / "moved").status_code == 303
    assert client.get("/projects/1/remove").status_code == 200
    assert remove(client, 1).status_code == 303
    assert paths(data_folder) == [str((tmp_path / "moved").resolve())]


# AC-5


def test_records(client: TestClient, repo: Path, data_folder: Path) -> None:
    add(client, repo)
    remove(client, 1)
    add(client, repo)
    assert actions(data_folder) == [
        ("Dana Okafor", "add_repo", 1, "ledger-web", str(repo), "done"),
        ("Dana Okafor", "remove_repo", 1, "ledger-web", str(repo), "done"),
        ("Dana Okafor", "add_repo", 2, "ledger-web", str(repo), "done"),
    ]
    for (at,) in rows(data_folder, "SELECT at FROM actions UNION SELECT added_at FROM repos"):
        when = datetime.fromisoformat(at)
        assert when.utcoffset() == timedelta(0)
        assert abs(datetime.now(UTC) - when) < timedelta(minutes=1)
    assert rows(data_folder, "SELECT added_by FROM repos") == [("Dana Okafor",)]


def test_a_change_and_its_record_are_saved_together(
    client: TestClient, repo: Path, tmp_path: Path, data_folder: Path
) -> None:
    add(client, repo)
    other = make_repo(tmp_path / "other")
    fail = "CREATE TRIGGER fail BEFORE INSERT ON actions BEGIN SELECT RAISE(ABORT, 'no'); END"
    rows(data_folder, fail)
    assert add(client, other).status_code == 500
    assert remove(client, 1).status_code == 500
    assert paths(data_folder) == [str(repo)]
    rows(data_folder, "DROP TRIGGER fail")
    assert add(client, other).status_code == 303
    assert paths(data_folder) == [str(repo), str(other)]
    assert len(actions(data_folder)) == 2


# AC-6


def test_nothing_in_the_repo_changes(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("a command was run")

    def snapshot() -> list[tuple]:
        files = [repo, *sorted(repo.rglob("*"))]
        return [(f, f.lstat().st_mode, f.lstat().st_mtime_ns, f.lstat().st_ctime_ns) for f in files]

    (repo / ".git/HEAD").write_text("ref: refs/heads/main\n")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    before = snapshot()
    assert add(client, repo).status_code == 303
    client.get("/projects")
    client.get("/projects/1/remove")
    assert remove(client, 1).status_code == 303
    assert snapshot() == before


# AC-10, AC-11


def test_names_and_paths_are_escaped_and_told_apart(client: TestClient, tmp_path: Path) -> None:
    name = "<img src=x>\"&'"
    folders = [make_repo(tmp_path / parent / name) for parent in ("one", "two")]
    for folder in folders:
        add(client, folder)
    page = client.get("/projects").text
    for shown in (page, client.get("/projects/1/remove").text, add(client, folders[0]).text):
        assert "<img" not in shown and "&lt;img src=x&gt;&#34;&amp;&#39;" in shown
        assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?! src=)|https?://", shown)
    assert text(page).count("Remove") == 2
    for folder in folders:
        assert str(folder) in text(page)


# AC-12


@pytest.mark.parametrize("action", ["add", "1/remove"])
def test_refused_requests_change_nothing(
    client: TestClient, repo: Path, tmp_path: Path, data_folder: Path, action: str
) -> None:
    add(client, repo)
    data = {"csrf": csrf(client, "/"), "path": str(make_repo(tmp_path / "other"))}
    url = f"/projects/{action}"
    for origin in FOREIGN:
        assert client.post(url, data=data, headers={"Origin": origin}).status_code == 403
    for token in ("", "wrong"):
        response = client.post(url, data=data | {"csrf": token}, headers={"Origin": BASE})
        assert response.status_code == 403
    client.cookies.clear()
    assert client.post(url, data=data).status_code == 401
    assert client.get(url).headers["location"] == "/sign-in"
    assert paths(data_folder) == [str(repo)]
    assert len(actions(data_folder)) == 1


# AC-13


def test_repeated_requests(client: TestClient, repo: Path, data_folder: Path) -> None:
    add(client, repo)
    assert DUPLICATE in add(client, repo).text
    assert len(actions(data_folder)) == 1
    remove(client, 1)
    assert remove(client, 1).status_code == 404
    assert len(actions(data_folder)) == 2


@pytest.mark.parametrize("repo_id", ["2", "0", "-1", "abc", "01", "9" * 30, "9" * 5000])
def test_unknown_ids(client: TestClient, repo: Path, data_folder: Path, repo_id: str) -> None:
    add(client, repo)
    response = client.get(f"/projects/{repo_id}/remove")
    assert (response.status_code, response.text.lower()) == (404, "not found")
    assert remove(client, repo_id).status_code == 404
    assert paths(data_folder) == [str(repo)]
    assert len(actions(data_folder)) == 1


# AC-14


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_only_the_owner_can_read_the_database(tmp_path: Path) -> None:
    Store(tmp_path / "a/b/data")
    for folder in ("a", "a/b", "a/b/data"):
        assert mode(tmp_path / folder) == 0o700
    assert mode(tmp_path / "a/b/data/crewboard.db") == 0o600


def test_an_existing_folder_keeps_its_permissions(tmp_path: Path) -> None:
    folder = tmp_path / "open"
    folder.mkdir()
    folder.chmod(0o755)
    (folder / "crewboard.db").touch(0o644)
    Store(folder)
    assert mode(folder) == 0o755
    assert mode(folder / "crewboard.db") == 0o600


def test_a_restart_keeps_repos_and_records(
    client: TestClient, repo: Path, data_folder: Path
) -> None:
    add(client, repo)
    with new_client() as restarted:
        sign_in(restarted)
        assert str(repo) in restarted.get("/projects").text
    assert len(actions(data_folder)) == 1
    assert rows(data_folder, "PRAGMA user_version") == [(1,)]
