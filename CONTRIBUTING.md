# Contributing to Crewboard

Thank you for your interest. Crewboard is early and has one maintainer.

## What you can send now

**Issues only.** Bug reports, ideas and questions are welcome. Pull requests, for code or documents,
are not accepted yet, and may be closed without review.

This is because application code here is built through
[swfactory](https://github.com/sunilkalkunte/swfactory), with a spec a person approves, independent
reviews and a merge gate. There is no agreed way yet to put outside code through that. This will be
looked at again when swfactory's control interface exists.

Do not report a security problem in an issue. See [SECURITY.md](SECURITY.md).

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## How changes are made

- Features come from [docs/backlog.md](docs/backlog.md), one at a time and in order, each at most 400
  lines of production code.
- Application code goes through swfactory: `/swfactory:new`, `/swfactory:approve`,
  `/swfactory:build`.
- Documents and repository settings are changed by hand.
- Every change reaches `main` through a pull request that passes the `checks` job, as a squash merge
  of signed commits.

## Working on a copy

Install and run as in the [README](README.md#install-and-run). For the tests and tools:

    source .venv/bin/activate
    pip install --require-hashes -r requirements-dev.lock
    python -m pytest -q
    ruff check .
    mypy app

`CLAUDE.md` mentions `~/Code/swfactory`. That is the maintainer's checkout: use the
[swfactory repository](https://github.com/sunilkalkunte/swfactory) instead.

The git hooks are optional. Install [pre-commit](https://pre-commit.com), then run
`pre-commit install`.

## Dependencies

Runtime packages are pinned in `requirements.txt` and development ones in `requirements-dev.txt`.
After changing either, regenerate both `.lock` files with the commands in `CLAUDE.md`. Dependabot does
not do this, so its Python updates fail CI until the locks are regenerated.
