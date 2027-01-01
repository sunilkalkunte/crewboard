# Crewboard

The web interface for swfactory: a live view, an audit history and control across a developer's repositories.

swfactory owns the whole flow: agents, reviews, verdicts and the merge gate. Crewboard does not work without it and must not re-implement any part of it.

## Read first

- `design/features.md`: what to build, in what order. If it is missing, stop and say so.
- `design/project/`: the UI design (`*.dc.html`, one file per screen). A reference for layout and behaviour, not production code. Follow the design. If something is missing or cannot be built as drawn, say so before inventing a replacement.
- `docs/architecture.md`, `docs/backlog.md`, `docs/swfactory-gaps.md`.
- swfactory's source is at https://github.com/sunilkalkunte/swfactory. The maintainer keeps a checkout in `~/Code/swfactory`. Never edit it.

## Stack

Python 3.12, FastAPI, Jinja templates, HTMX (the pinned copy in `app/static/`, no CDN), server-sent events, SQLite, pytest, ruff, mypy, plain CSS. Runtime dependencies go in `requirements.txt` and development ones in `requirements-dev.txt`, pinned. CI installs from the hashed `.lock` files, so regenerate them after changing either (see Commands).

## Safety rules

- Listen on 127.0.0.1 only. Require a local login token and protect every action against cross-site requests.
- Change nothing in a registered repo except through swfactory's control interface.
- Never add a way around the gate.
- Treat everything read from a repo as untrusted: escape it, never execute it, and do not follow paths that lead outside the repo.
- Record which person took each action in Crewboard. Never log or store secrets.

## Sign-in

A local access token. No username or password. Crewboard creates a random token at start and prints it in the terminal, and the person pastes it into the Sign in screen. Never put the token in a URL, a log file or the repo. After sign-in, use a session cookie that is HttpOnly and SameSite=Strict. A restart creates a new token and ends old sessions. The person's name comes from `git config --global user.name`.

## What Crewboard may read in a registered repo

- `.factory/<id>/status.json` and `.factory/events.jsonl`
- `.factory/<id>/spec.md` and `factory.config.json`
- `.factory/<id>/round-<n>/{security,code,ux,approver}.json` (format: `core/verdict.schema.json` in swfactory)
- `.factory/<id>/round-<n>/diff.patch` and `checks.json`. Check output can contain secrets: show it escaped, never store or log it

Crewboard may also check that `.git` exists, to tell that a path is a Git repository. It reads nothing inside it.

Nothing else. In particular, run no `git` command in a registered repo.

The control interface is not built yet. Do not build a substitute for it. Features that need it wait. If a screen needs something that is missing, record it in `docs/swfactory-gaps.md` and say so. Do not guess and do not work around it.

## Commands

Set up once:

    python3.12 -m venv .venv
    .venv/bin/pip install --require-hashes -r requirements-dev.lock

Regenerate the lockfiles (needs [uv](https://docs.astral.sh/uv/)):

    uv pip compile --universal --generate-hashes --python-version 3.12 requirements.txt -o requirements.lock
    uv pip compile --universal --generate-hashes --python-version 3.12 requirements-dev.txt -o requirements-dev.lock

Activate before starting Claude Code, every time. The factory runs the plain command names, so they must resolve to `.venv`:

    source .venv/bin/activate && claude

Test, lint and type check:

    python -m pytest -q
    ruff check .
    mypy app

Secrets are scanned with `gitleaks`, which must be installed.

## How we work

- All application code goes through swfactory: `/swfactory:new`, `/swfactory:approve`, `/swfactory:build`, run by the user. Never write application code outside that flow.
- One feature at a time, in backlog order. Do not build ahead.
- At most 400 lines of production code per feature. Split a feature that would be larger.
- Every spec names the design screen it implements.
- Push nothing unless the user asks.
