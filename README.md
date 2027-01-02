# Crewboard

A local web interface for [swfactory](https://github.com/sunilkalkunte/swfactory): see what its
agents are doing across your repositories.

swfactory owns the whole flow: agents, reviews, verdicts and the merge gate. Crewboard shows what
swfactory records and does not work without it.

## Status

Early and incomplete. There is no release yet. Today Crewboard only watches: it cannot start,
approve, stop or merge anything.

| Screen | State |
| --- | --- |
| Sign in | Built |
| Projects: add, remove and check repositories | Built |
| Board | Built: lists what needs you, above the tasks in four columns |
| Task detail | Stages, agent activity, review verdicts, the diff and check results |
| Spec approval | The spec view is built: the whole spec with its risk. Approving is not built |
| Inbox | A read-only list of the tasks that need a human, with the recorded reasons. Answering is not built |
| Audit | Built: swfactory's events and Crewboard's own actions, with filters and CSV export |
| Metrics | First-round pass rate, as a count, for one repository, with the tasks counted. Lead time shows "Data missing". The other measures are not built |
| Merge review, New task, Settings | Not built |

Approving, starting, stopping and merging also need a control interface in swfactory that does not
exist yet. What is planned, and in what order, is in [docs/backlog.md](docs/backlog.md).

## Requirements

- macOS or Linux. Windows is not supported.
- Python 3.12
- Git, with your name set: `git config --global user.name "Your Name"`
- swfactory, set up in each repository you add. Follow its
  [quickstart](https://github.com/sunilkalkunte/swfactory/blob/main/docs/quickstart.md), which needs
  Claude Code. Crewboard was last checked against swfactory plugin 0.1.0, commit `cc5b536`.
- For working on Crewboard itself, [gitleaks](https://github.com/gitleaks/gitleaks)

## Install and run

    git clone https://github.com/sunilkalkunte/crewboard.git
    cd crewboard
    python3.12 -m venv .venv
    .venv/bin/pip install --require-hashes -r requirements.lock
    .venv/bin/python -m app

Crewboard prints its address, `http://127.0.0.1:8765`, and an access token. Use `--port` for another
port. It starts only when its output is a terminal, so that the token is not written to a file.

## Sign in

There is no username or password. Open the address and paste the token from the terminal. A restart
makes a new token and ends every session. Your name in Crewboard is your global Git `user.name`.

Then open Projects and add the full path of a repository.

## What it reads and stores

Crewboard listens on 127.0.0.1 only.

In a registered repository it reads `factory.config.json`, `.factory/events.jsonl`, and each task's
`status.json` and `spec.md`. The spec view shows `spec.md` in full. For Task detail it also reads the
reviewers' verdicts and `checks.json` of each round, and the newest round's `diff.patch`. Check output
and the diff can contain secrets: they are shown on the page and never stored or logged.
Crewboard checks that `.git` exists. It changes nothing in the repository and runs no command there.

It stores the registered repositories, and who added or removed each one and when, in
`~/.crewboard/crewboard.db`. That history stays after a repository is removed. Set
`CREWBOARD_DATA_DIR` to a full path to keep it elsewhere. The token and sessions are kept in memory
only.

## Development

    source .venv/bin/activate
    pip install --require-hashes -r requirements-dev.lock
    python -m pytest -q
    ruff check .
    mypy app

## Security

See [SECURITY.md](SECURITY.md) for how to report a problem and for known limits.

## Licence

[Apache-2.0](LICENSE). Bundled fonts and htmx keep their own licences: see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
