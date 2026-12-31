"""Starts Crewboard: python -m app [--port N]"""

import argparse
import secrets
import socket
import sqlite3
import subprocess
import sys

import uvicorn

from app.store import NewerDatabase, Store, data_folder
from app.web import create_app

ADDRESS = "127.0.0.1"


def port_number(text: str) -> int:
    if not (text.isascii() and text.isdigit() and len(text) <= 5 and 1 <= int(text) <= 65535):
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number from 1 to 65535")
    if int(text) == 80:
        # Browsers leave ":80" out of Host and Origin, so every request would be refused.
        raise argparse.ArgumentTypeError("port 80 does not work with Crewboard, choose another")
    return int(text)


def read_person() -> str:
    command = ["git", "config", "--global", "user.name"]
    try:
        result = subprocess.run(
            command, check=False, capture_output=True, encoding="utf-8", errors="replace"
        )
    except OSError as error:
        sys.exit(f"Crewboard cannot run git to read your name: {error}. Install git and try again.")
    name = result.stdout.strip()
    if result.returncode or not name:
        said = result.stderr.strip()
        problem = f"git reported a problem:\n{said}\nFix it, or set" if said else "git has none. Set"
        sys.exit(
            f"Crewboard needs your name, and {problem} your name and try again:\n"
            '  git config --global user.name "Your Name"'
        )
    return name


def open_store() -> Store:
    try:
        folder = data_folder()
    except (ValueError, RuntimeError) as error:  # a relative folder, or no home folder
        sys.exit(f"Crewboard cannot tell where to keep its database: {error}")
    try:
        return Store(folder)
    except NewerDatabase:
        sys.exit(f"The database in {folder} is from a newer version of Crewboard. Use that one.")
    except (OSError, sqlite3.Error) as error:
        sys.exit(f"Crewboard cannot use its database in {folder}: {error}.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description="Start Crewboard.")
    parser.add_argument("--port", type=port_number, default=8765, help="default: 8765")
    port = parser.parse_args().port
    if sys.stdout is None or not sys.stdout.isatty():
        sys.exit(
            "Crewboard prints a secret access token, so it only starts when its output is a "
            "terminal. Run it without redirecting the output."
        )
    person = read_person()
    store = open_store()
    try:
        listener = socket.create_server((ADDRESS, port))
    except OSError as error:
        sys.exit(f"Crewboard cannot use port {port}: {error.strerror}. Try another with --port.")

    token = secrets.token_urlsafe(32)
    # The streams of open pages never end on their own, so they ask whether Crewboard is stopping.
    app = create_app(port, token, person, store, lambda: server.should_exit)
    config = uvicorn.Config(
        app,
        access_log=False,
        log_level="warning",
        proxy_headers=False,
        ws="none",
        timeout_graceful_shutdown=4,
    )
    server = uvicorn.Server(config)
    print(f"Crewboard: http://{ADDRESS}:{port}\nAccess token: {token}", flush=True)
    try:
        server.run(sockets=[listener])
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
