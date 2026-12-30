"""Starts Crewboard: python -m app [--port N]"""

import argparse
import secrets
import socket
import subprocess
import sys

import uvicorn

from app.web import create_app

ADDRESS = "127.0.0.1"


def port_number(text: str) -> int:
    if not (text.isascii() and text.isdigit() and len(text) <= 5 and 1 <= int(text) <= 65535):
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number from 1 to 65535")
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
        sys.exit(
            "Crewboard needs your name, and git has none. Set it and try again:\n"
            '  git config --global user.name "Your Name"'
        )
    return name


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
    try:
        listener = socket.create_server((ADDRESS, port))
    except OSError as error:
        sys.exit(f"Crewboard cannot use port {port}: {error.strerror}. Try another with --port.")

    token = secrets.token_urlsafe(32)
    config = uvicorn.Config(
        create_app(port, token, person),
        access_log=False,
        log_level="warning",
        proxy_headers=False,
        ws="none",
    )
    print(f"Crewboard: http://{ADDRESS}:{port}\nAccess token: {token}", flush=True)
    try:
        uvicorn.Server(config).run(sockets=[listener])
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
