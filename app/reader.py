"""The only code that reads files in a registered repository. All of their content is untrusted."""

import errno
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, NamedTuple

VERSION = 1
SMALL = 1_048_576
LARGE = 10_485_760
TASK = re.compile("[a-z0-9][a-z0-9-]*")
# O_PATH on Linux, and O_SEARCH on macOS, which Python does not name. Neither needs permission to
# list the folder. With O_NOFOLLOW, a link is refused.
FOLDER = getattr(os, "O_PATH", 0x40000000) | os.O_DIRECTORY | os.O_NOFOLLOW
GONE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)
# RecursionError: JSON that is nested too deep. Invalid JSON and UTF-8 are ValueErrors.
BROKEN = (OSError, ValueError, RecursionError)


class Broken(ValueError):
    """Content or a file that Crewboard refuses, although Python would take it."""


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
    for part in path.split("/"):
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
            raise Broken("not a regular file")
        data = file.read(limit + 1)
    if len(data) > limit:
        raise Broken("too large")
    return data


def refuse(constant: str) -> None:
    raise Broken("NaN and Infinity are not JSON")


JSON = json.JSONDecoder(parse_constant=refuse)


def parse(data: bytes) -> dict[str, Any]:
    value = JSON.decode(data.decode())
    if not isinstance(value, dict):
        raise Broken("not an object")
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


def status_versions(factory: int) -> Iterator[int | None]:
    with opened(factory, ".", os.O_RDONLY | os.O_DIRECTORY) as listing:
        names = os.listdir(listing)
    for name in filter(TASK.fullmatch, names):
        try:
            mode = os.stat(name, dir_fd=factory, follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
                with opened(factory, name, FOLDER) as task:
                    yield version(read(task, "status.json", SMALL))
        except FileNotFoundError:
            pass
        except BROKEN:
            yield None
