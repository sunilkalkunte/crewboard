# Crewboard architecture

Based on swfactory `1f04641` (plugin 0.1.0). Gap numbers (G1, G2, …) refer to [swfactory-gaps.md](swfactory-gaps.md).

## Components

One Python process on 127.0.0.1, serving one person's browser.

    browser (HTMX, SSE) ── web ──┬── reader ── registered repos (read only)
                                 ├── store  ── SQLite (Crewboard's own data)
                                 └── control ── swfactory control interface (not built; Release 2 and 3)

| Component | Does | From |
| --- | --- | --- |
| web | FastAPI routes, Jinja templates, plain CSS, HTMX fragments | F01, F02 |
| access | Binds to 127.0.0.1, checks the `Host` header, Sign in screen, token, session, sign out, cross-site request protection, the person's name | F01 |
| store | SQLite: registered repos and Crewboard's own actions | F03 |
| reader | The only code that touches a registered repo. Opens the permitted files, validates them, returns typed records or a named problem | F05 |
| views | Turns records into board, task, inbox, audit and metrics data | F06 onwards |
| live | Watches the permitted files for changes and tells the browser over SSE which panel to fetch again | F07 |
| control | Calls swfactory's control interface and shows accepted or refused. Not started until swfactory ships it | F17 |

### Reader rules

- Only the paths listed in `CLAUDE.md`. A task id must match `[a-z0-9][a-z0-9-]*`, as swfactory requires.
- Resolve each path and refuse it if it leaves the registered repo, symlinks included. Never open anything under `.factory/<id>/worktree`.
- Read regular files only, up to a size limit.
- `status.json` and each event line carry `version`. Refuse a version other than `1` and say so.
- A missing file is normal. A broken file, or a partial last line in `events.jsonl`, is shown as a problem and does not break the page.
- Everything read is text to escape. Nothing from a repo is rendered as HTML, run, or passed to a shell.

## Data model

Files in the repos are the source of truth for tasks. Crewboard does not copy them into its database; it reads them when asked.

### SQLite

| Table | Columns | Added by |
| --- | --- | --- |
| `repos` | id, name, path (resolved, unique), added_at, added_by | F03 |
| `actions` | id, at, person, repo_id, repo_name, repo_path, task_id, action, result, reason | F03 (register, remove); extended by F18 onwards |

The schema version is kept in `PRAGMA user_version`.

The database is `~/.crewboard/crewboard.db`, readable only by the user who runs Crewboard. The environment variable `CREWBOARD_DATA_DIR` moves the folder; tests use it to stay away from real data. The database lives outside every registered repo, so a repo that contains its folder is refused.

Each action record keeps the repo's name and path, so history can still name a removed repo. Repo ids are never reused. Only successful adds and removes are recorded, not refused attempts.

### Registering and removing repos

The design does not draw these, so they are decided here.

- "+ Add repository" on Projects leads to a labelled path field, which takes an absolute path or one starting with `~`.
- A missing path, a path that is not a Git repository and an already registered repo are reported next to the field, and the typed path is kept.
- Each repo has a "Remove" control that opens a separate confirmation page. It names the repo and path, says that no files are deleted, and offers Cancel and Remove.
- These are plain forms, with no new JavaScript.

While no repo is registered, Board (`/`) and Projects show the design's first-run panel. Its heading, first paragraph and step 1 are as drawn. Steps 2 and 3 read "Check its test command in factory.config.json" and "Set the protected paths in factory.config.json", because Crewboard cannot do either. "Choose a repository" leads to the add field on Projects.

In F03, Projects shows only the list of repos (folder name and path), add and remove. Settings stay with F27, and the installed version and "Setup needed" state with F04, so a repo without swfactory can be added.

### Sign-in

1. At start, Crewboard creates a random token and prints it, not through logging. If output is not a terminal, it does not start and says why, so the token cannot land in a log file.
2. The person pastes it into the Sign in screen, which posts it in the request body. It is never in a URL, a log file or the repo.
3. A session cookie (HttpOnly, SameSite=Strict) follows. Token and sessions are in memory only, so a restart creates a new token and ends old sessions.

`person`, in `added_by` and `actions`, is `git config --global user.name`, read at start. The token proves access, not identity: the name is a label.

### Read from each repo

| Record | File | Fields used |
| --- | --- | --- |
| Task status | `.factory/<id>/status.json` | state, risk, round, branch, commit, checks (name, exit code), verdicts (counts), changed_lines, reasons, ci, pr, updated |
| Event | `.factory/events.jsonl` | time, task, actor, model, commit, action, result |
| Spec | `.factory/<id>/spec.md` | front matter; title; Requirement, Summary, Acceptance criteria, Out of scope, UI, Risk, Size, Decisions, Open questions |
| Verdict | `.factory/<id>/round-<n>/<reviewer>.json` | reviewer, sha, verdict, summary, findings (severity, file, line, message), criteria (id, met, evidence) |
| Checks | `.factory/<id>/round-<n>/checks.json` | sha, base, passed, changed_lines, results (name, command, exit_code, output) |
| Diff | `.factory/<id>/round-<n>/diff.patch` | changed files and lines |
| Config | `factory.config.json` | commands, models, limits, pr, protected_paths, reviewers, ui_paths |

Not permitted, although swfactory writes them: `result.json`, `run.json`, `approval.json`, and git itself. The only other access to a repo is a check that `.git` exists.

## How swfactory's data maps to screens

### Task states and board columns

| `status.state` | Column | Card label |
| --- | --- | --- |
| `approved` | Open | Approved, not started |
| `building` | In progress | Building |
| `checking` | In progress | Checking |
| `checks_failed` | In progress | Checks failed |
| `reviewing` | In progress | In review |
| `waiting_for_ci` | In progress | Waiting for CI |
| `awaiting_approval` | Waiting on you | Approve spec |
| `would_merge` | Waiting on you | Ready to merge |
| `needs_human` | Waiting on you | Needs human |
| none | Done | Nothing can reach this column (G1) |

Consequences to keep visible in the UI:

- A task merged by hand stays in **Waiting on you**, because nothing records the merge (G1).
- A state is the last thing recorded. A stopped or crashed build keeps showing `building` or `checking`, so cards show the age of `updated` (G14).
- There is no task before its spec exists, so a queued goal cannot be shown (G2).

### Screens

| Screen | Data | Actions | What is missing |
| --- | --- | --- | --- |
| Sign in | Crewboard's token and session | Sign in, sign out | Nothing |
| Board | status.json of every task; title from spec.md; repo name from the registry | Open a task | Done column, agent strip, "Medium" risk (G1, G6, G15) |
| Task detail | status.json, that task's events, verdict, checks and diff files of each round | Start, stop (Release 3) | Agent activity (G6) |
| Spec approval | spec.md, status.json | Approve, send back (Release 2) | Files likely to change, required verdicts (G9) |
| Inbox | Queue and badge: `needs_human`. "Also waiting": `awaiting_approval` and `would_merge` | Answer (Release 2) | Questions (G5) |
| Merge review | spec.md, status.json, approver.json and other verdicts, factory.config.json | Merge, send back (Release 3) | Gate conditions, merge (G10) |
| Audit | events.jsonl of every repo, plus Crewboard's `actions` | Filter, export | Names of people, merges (G1, G7) |
| Metrics | Events and status of one repo | Filter, list the tasks counted | Merge data (G1, G11) |
| Projects | Registry, factory.config.json | Add, remove, check again | Installed version, changing settings (G8, G12) |
| New task | Registry | Start a task (Release 3) | Control interface |

### Reading events correctly

- Stages on Task detail are inferred: `spec_written` and `approval` (Spec), `build_started` (Build), `checks_started` through `verdict` (Review n, counted by `checks_started` events), the gap to the next `checks_started` (Fix), the `approver` verdict, then `gate`.
- The builder writes no event of its own. `model` is the model the config asks for, not one confirmed to have run.
- The approval hook runs while the spec still says `draft`. Expect `approval` by `person`, result `recorded`, with status still `awaiting_approval`, followed by `spec_written` by `session` when the skill changes the status line. A real edit after approval, which voids it, writes the same event, and the log cannot tell the two apart (G23). Audit says "Spec file changed (by session)" for both.
- Show a verdict as current only when its `sha` equals `status.commit`. Older ones are history.
- Crewboard never computes a gate result, checks an approval hash or applies an escalation rule. It shows what swfactory recorded.

## Actions

| Action | How | Available |
| --- | --- | --- |
| Register, remove a repo | Crewboard's own database; the repo is not touched | Now (F03) |
| Approve, send back, answer, stop, start, create a task | swfactory's control script (PLAN.md step 4, part 2) | When built |
| Merge | swfactory's merge script (step 4, part 3). Needs `"pr": true`. No override | When built |
| Change settings | No route, and none planned (G12) | Not available |

Two things about the planned merge script affect how Crewboard is run. It refuses if Crewboard was started from inside Claude Code, so start Crewboard from your own terminal. It refuses a repo without `"pr": true`; this repository has `"pr": false`.

## Live updates

There is no connection to swfactory: Crewboard reads files. "Lost connection" therefore means the browser has lost Crewboard, and the banner says "Connection to Crewboard lost".

The server checks file modification times on an interval and sends an SSE message naming what changed. The browser swaps one card or panel at a time, so focus and typed text survive (design style sheet, HTMX notes). The pinned HTMX file does not include its SSE extension; F07 decides between pinning that extension and a few lines of `EventSource`.
