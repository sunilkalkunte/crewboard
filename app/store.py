"""Crewboard's own data: the registered repositories and who added or removed them."""

import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

VERSION = 1
SCHEMA = (
    # AUTOINCREMENT, so that the id of a removed repo is never used again.
    """CREATE TABLE repos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
        added_at TEXT NOT NULL, added_by TEXT NOT NULL
    )""",
    """CREATE TABLE actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, person TEXT NOT NULL,
        action TEXT NOT NULL, repo_id INTEGER NOT NULL, repo_name TEXT NOT NULL,
        repo_path TEXT NOT NULL, result TEXT NOT NULL
    )""",
    f"PRAGMA user_version = {VERSION}",
)
CLOSED = "Crewboard cannot open this path."


class NewerDatabase(Exception):
    """The database has a schema version that this Crewboard does not know."""


class Refused(Exception):
    """Why a repository cannot be added, in words for the person."""


class Repo(NamedTuple):
    id: int
    name: str
    path: str


class Action(NamedTuple):
    at: str
    person: str
    action: str
    repo: Repo


def data_folder() -> Path:
    given = os.environ.get("CREWBOARD_DATA_DIR")
    if not given:
        return Path.home() / ".crewboard"
    if not given.startswith("/"):
        raise ValueError(f"CREWBOARD_DATA_DIR must be a full path, starting with /, not {given!r}.")
    return Path(given)


def find_repo(typed: str) -> str:
    """The resolved path of the repository at a typed path. Reads nothing in the repository."""
    path = typed.strip()
    if not path:
        raise Refused("Enter the path to a repository.")
    try:
        if path == "~" or path.startswith("~/"):
            path = f"{Path.home()}{path[1:]}"
        if not path.startswith("/"):
            raise Refused("Enter a full path, starting with / or ~.")
        path = os.path.realpath(path, strict=True)
        path.encode()  # a name that is not valid text can be neither stored nor shown
        if not stat.S_ISDIR(os.stat(path).st_mode):
            raise NotADirectoryError
    except (FileNotFoundError, NotADirectoryError):
        raise Refused("There is no folder at this path.") from None
    except (OSError, ValueError, RuntimeError):
        raise Refused(CLOSED) from None
    try:
        os.lstat(os.path.join(path, ".git"))
    except FileNotFoundError:
        raise Refused("This folder is not a Git repository.") from None
    except OSError:
        raise Refused(CLOSED) from None
    return path


def same_folder(one: str | Path, other: str | Path) -> bool:
    """Compares the folders and not the text, which can differ in letter case."""
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


class Store:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(os.path.realpath(folder))
        for part in (*reversed(self.folder.parents), self.folder):
            if not part.exists():
                part.mkdir(0o700, exist_ok=True)
        file = self.folder / "crewboard.db"
        # Created here, because SQLite would let others read it.
        os.close(os.open(file, os.O_RDWR | os.O_CREAT, 0o600))
        # The pages run in one thread, but not always in the one that opens the database.
        self.db = sqlite3.connect(file, check_same_thread=False)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version > VERSION:
                raise NewerDatabase
            if version < VERSION:
                for statement in SCHEMA:
                    self.db.execute(statement)
        file.chmod(0o600)

    def repos(self) -> list[Repo]:
        rows = self.db.execute("SELECT id, name, path FROM repos ORDER BY name, path")
        return [Repo(*row) for row in rows]

    def actions(self) -> list[Action]:
        """What was done in Crewboard, the earliest first."""
        rows = self.db.execute(
            "SELECT at, person, action, repo_id, repo_name, repo_path FROM actions ORDER BY id"
        )
        return [Action(at, person, action, Repo(*repo)) for at, person, action, *repo in rows]

    def add(self, typed: str, person: str) -> None:
        path = find_repo(typed)
        if any(same_folder(path, part) for part in (self.folder, *self.folder.parents)):
            raise Refused(
                "This repository contains Crewboard's own data folder, so it cannot be added."
            )
        name = os.path.basename(path)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if any(path == repo.path or same_folder(path, repo.path) for repo in self.repos()):
                raise Refused("This repository is already registered.")
            at = datetime.now(UTC).isoformat(timespec="seconds")
            added = self.db.execute(
                "INSERT INTO repos (name, path, added_at, added_by) VALUES (?, ?, ?, ?)",
                (name, path, at, person),
            )
            self.record(at, person, "add_repo", Repo(added.lastrowid or 0, name, path))

    def remove(self, repo: Repo, person: str) -> bool:
        """False when the repo was already removed."""
        with self.db:
            if not self.db.execute("DELETE FROM repos WHERE id = ?", (repo.id,)).rowcount:
                return False
            at = datetime.now(UTC).isoformat(timespec="seconds")
            self.record(at, person, "remove_repo", repo)
        return True

    def record(self, at: str, person: str, action: str, repo: Repo) -> None:
        """Only inside the transaction that makes the change."""
        self.db.execute(
            "INSERT INTO actions (at, person, action, repo_id, repo_name, repo_path, result) "
            "VALUES (?, ?, ?, ?, ?, ?, 'done')",
            (at, person, action, *repo),
        )
