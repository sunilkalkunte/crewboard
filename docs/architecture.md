# Crewboard architecture

Based on swfactory `cc5b536` (plugin 0.1.0). Gap numbers (G1, G2, …) refer to [swfactory-gaps.md](swfactory-gaps.md).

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
| reader | The only code that reads a registered repo's files. Opens the permitted files, validates them, returns typed records or a named problem | F04, F05, F06 |
| views | Turns records into board, task, inbox, audit and metrics data | F06 onwards |
| live | Runs checks with the reader's `watch` and tells open pages over SSE that a check was completed, and whether the Board may have changed | F07 |
| control | Calls swfactory's control interface and shows accepted or refused. Not started until swfactory ships it | F17 |

### Reader rules

- Only the paths listed in `CLAUDE.md`. A task id must match `[a-z0-9][a-z0-9-]*`, as swfactory requires.
- Open each folder and file one step at a time and follow no symbolic link, even one that stays inside the repo. A registered path that now goes through a link is refused. Never open anything under `.factory/<id>/worktree`.
- Read regular files only, up to a size limit.
- `status.json` and each event line carry `version`. Refuse a version other than `1` and say so.
- A missing file is normal. A broken file is returned as a named problem, and a partial last line in `events.jsonl` is flagged. Neither may break a page.
- Everything read is text to escape. Nothing from a repo is rendered as HTML, run, or passed to a shell.

### Setup and version check (F04)

F04 adds a minimal safe reader for `factory.config.json`, the status files and the event log. It checks only that the config is readable and what the format version is. It follows the reader rules above. F05 adds full records (below); Projects shows the same states as before.

The design does not draw all of these, so they are decided here.

| Found in a repo | Chip | Text | Button |
| --- | --- | --- | --- |
| No `factory.config.json` | Setup needed | As drawn | Check again |
| A config that cannot be read (invalid JSON, not a regular file, too large, a link) | Setup needed | "<repo>: factory.config.json cannot be read". "Fix the file in the repository, then check again." | Check again |
| The repo folder is gone | Folder not found | "Crewboard cannot find this folder. Restore it, or remove the repository." | Check again |
| A status or event file with a readable `version` other than 1 | Update Crewboard | "This swfactory is newer than Crewboard supports". "Crewboard reads file format version 1. A file in this repository uses another version." "Update Crewboard, then check again." | Check again |
| A status or event file whose version cannot be determined | none | "Some swfactory files could not be checked." | none |

A missing status or event file is normal. The installed swfactory version is shown as unknown, and the too-old state is not built (G8). "All actions are off" is left out of the too-new state, because there are no swfactory actions yet.

### Records and problems (F05)

No page calls these two yet; the Board has its own calls (below). Both read the files afresh on every call.

| Call | Gives |
| --- | --- |
| `records(path)` | Every task (a status record, "missing" or a problem) and the event log, or one problem for the whole repository |
| `task(path, task_id)` | One task's status record, "missing" or a problem |

- A problem holds a path within the repo, a fixed reason and, for unexpected content, a field name. It never holds file content or a system error message.
- A `status.json` with a missing or wrongly typed field, or an unknown state, is refused as a whole. Extra fields are ignored.
- The event log keeps file order and identical lines. It skips a bad line and counts it as broken, unsupported version or unexpected content, and flags a half-written last line.
- Every line of the event log is parsed on each call, so a page must not call the reader on the event loop. F08 limits the number of lines (see the backlog).
- `time` and `updated` are kept as text. All text in a record is still untrusted, including `pr`, `branch` and `commit`.

### Board and Task detail address (F06)

| Call | Gives |
| --- | --- |
| `board(path)` | Every task (a status record with its title, "missing" or a problem), or one problem for the whole repository |
| `titled_task(path, task_id)` | The same for one task |

- Both open only `status.json` and `spec.md`, and `spec.md` only when the status record is valid. They never open `events.jsonl`. The pages call them off the event loop, on every request.
- The title is the first line of `spec.md` that starts with `# `, after any front matter, cut to 200 characters. Without a usable title, the card shows the task id. That is not a problem to report.
- A task folder with no `status.json` is reported only if it holds something named `spec.md`, which is not opened.
- `app/views.py` places each task in its column, orders the cards and words the reasons.

The design draws no state for tasks that cannot be read, so it is decided here. A "Could not be read" section above the columns lists each such task (repo, task id, path within the repo, reason) and each repo that cannot be read at all (repo, path, reason). Its entries are in no column count and open nothing. The reasons are Crewboard's own fixed wording. The section is absent when there is nothing to list.

A card opens `/repos/<repo id>/tasks/<task id>`, with the registry's repo id, because task ids can repeat across repos. Until F08 the page shows only the title and "This screen is not built yet." An unknown repo, or a task without a valid `status.json`, gives 404.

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
| Task status | `.factory/<id>/status.json` | version, id, state, risk, round, branch, commit, checks (name, exit code), verdicts (counts), changed_lines, reasons, ci, pr, updated |
| Event | `.factory/events.jsonl` | version, time, task, actor, model, commit, action (`merge` included), result |
| Spec | `.factory/<id>/spec.md` | front matter; title; Requirement, Summary, Acceptance criteria, Out of scope, UI, Risk, Size, Decisions, Open questions |
| Verdict | `.factory/<id>/round-<n>/<reviewer>.json` | reviewer, sha, verdict, summary, findings (severity, file, line, message), criteria (id, met, evidence) |
| Checks | `.factory/<id>/round-<n>/checks.json` | sha, base, passed, changed_lines, results (name, command, exit_code, output) |
| Diff | `.factory/<id>/round-<n>/diff.patch` | changed files and lines |
| Config | `factory.config.json` | commands, models, limits, pr, auto_merge, preview, protected_paths, reviewers, ui_paths |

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
| `merged` | Done | Merged |

Consequences to keep visible in the UI:

- Only auto-merge records a merge, so **Done** holds auto-merged tasks only (G1, partly filled). A task merged by hand stays in **Waiting on you**.
- A change that is escalated or high risk is merged by hand, so it never reaches Done.
- A state is the last thing recorded. A stopped or crashed build keeps showing `building` or `checking`, so cards show the age of `updated` (G14).
- There is no task before its spec exists, so a queued goal cannot be shown (G2).

### Screens

| Screen | Data | Actions | What is missing |
| --- | --- | --- | --- |
| Sign in | Crewboard's token and session | Sign in, sign out | Nothing |
| Board | status.json of every task; title from spec.md; repo name from the registry | Open a task | Hand merges in Done, agent strip, "Medium" risk (G1, G6, G15) |
| Task detail | status.json, that task's events, verdict, checks and diff files of each round | Start, stop (Release 3) | Agent activity (G6) |
| Spec approval | spec.md, status.json | Approve, send back (Release 2) | Files likely to change, required verdicts (G9) |
| Inbox | Queue and badge: `needs_human`. "Also waiting": `awaiting_approval` and `would_merge` | Answer (Release 2) | Questions (G5) |
| Merge review | spec.md, status.json, approver.json and other verdicts, factory.config.json | Merge, send back (Release 3) | Gate conditions, merge (G10) |
| Audit | events.jsonl of every repo, plus Crewboard's `actions` | Filter, export | Names of people, hand merges (G1, G7) |
| Metrics | Events and status of one repo | Filter, list the tasks counted | Hand merge data, other metrics fields (G1, G11) |
| Projects | Registry, factory.config.json | Add, remove, check again | Installed version, changing settings (G8, G12) |
| New task | Registry | Start a task (Release 3) | Control interface |

### Reading events correctly

- Stages on Task detail are inferred: `spec_written` and `approval` (Spec), `build_started` (Build), `checks_started` through `verdict` (Review n, counted by `checks_started` events), the gap to the next `checks_started` (Fix), the `approver` verdict, then `gate`.
- The builder writes no event of its own. `model` is the model the config asks for, not one confirmed to have run.
- The approval hook runs while the spec still says `draft`. Expect `approval` by `person`, result `recorded`, with status still `awaiting_approval`, followed by `spec_written` by `session` when the skill changes the status line. A real edit after approval, which voids it, writes the same event, and the log cannot tell the two apart (G23). Audit says "Spec file changed (by session)" for both.
- A `merge` event by `publish` has the result `merged` or `not merged`. After `not merged` the state stays `would_merge`, and the reasons are not saved.
- When the builder says it was unsure, the gate now records that in `reasons` (G19, partly filled). "3 rounds are used up" is still not recorded.
- Show a verdict as current only when its `sha` equals `status.commit`. Older ones are history.
- Crewboard never computes a gate result, checks an approval hash or applies an escalation rule. It shows what swfactory recorded.

## Actions

| Action | How | Available |
| --- | --- | --- |
| Register, remove a repo | Crewboard's own database; the repo is not touched | Now (F03) |
| Approve, send back, answer, stop, start, create a task | swfactory's control script (PLAN.md step 4, part 2) | When built |
| Merge | swfactory's merge script. It is built, but only `publish.py` calls it, for auto-merge; it has no command of its own. No override | Not available to Crewboard |
| Change settings | No route, and none planned (G12) | Not available |

With `"auto_merge": true` and `"pr": true`, as in this repository, swfactory merges a low risk change that passes every check, without asking. Crewboard only shows the result.

## Live updates

There is no connection to swfactory: Crewboard reads files. "Lost connection" therefore means the browser has lost Crewboard, and the banner says "Connection to Crewboard lost".

### Watching

`watch(path)` in `app/reader.py` returns a value that differs from the earlier one when `board(path)` may give something else. It follows the reader rules above:

- It opens only the repo folder, `.factory` and the task folders, and no file. For each task it compares the type, permissions, identity, size and times of `status.json` and `spec.md`, so a link or a FIFO is neither followed nor waited for.
- It does not look at `events.jsonl`, `round-<n>` or `worktree`.
- A repo that cannot be read gives a problem, as with `board(path)`. That is a result like any other.

A **check** is one pass over the registered repos and `watch` for each of them. It runs off the event loop, 2 seconds after the previous one, and only while a stream is open. All streams share a check that is running, so one that hangs holds one thread.

### Stream

`GET /live` is an SSE stream and requires a session, like every page. Its events hold one fixed word and nothing from a repo:

| Event | Means |
| --- | --- |
| `changed` | A check was completed, and the Board may differ. The first completed check of a stream always counts as a change |
| `same` | A check was completed, and nothing changed |
| `waiting` | A check is still running or has failed. Crewboard is there, but the data gets older |

An event is due at most 3 seconds after the previous one. The stream ends when its session ends or Crewboard is stopping, so Ctrl+C does not wait for open tabs.

### In the browser

`app/static/live.js` runs on every signed-in page. It uses the browser's `EventSource`, not HTMX's SSE extension, which is not in the pinned file.

- **Data age**: the time since the browser last heard of a completed check. It is not the time since the last file change. A slow or failed check lets it grow without the connection counting as lost.
- **Board**: replaced as one area, `#board`, which is everything below the heading. HTMX fetches `/` and swaps that area on `changed`, soon after each connection, and once a minute so that card ages move. Focus returns to the same card or region by its `id`, or goes to the main content if that is gone. The scroll positions are put back. A response that is not the Board is never swapped in, and the fetch is tried again after 5 seconds.
- **Other pages** are never replaced, so typed text is safe. The design's note to swap one card or panel at a time is met by this one area, because the Board holds no field to type in.
- **HTMX** is loaded on the Board only, with eval, script tags, its injected styles and its history turned off. It keeps only the path of the Board, `/`, in the tab's session storage.
- **Lost connection or ended session**: `EventSource` cannot tell these apart. Before each connection the script asks for `/sign-in` without following a redirect. A redirect means that the session is valid, the form means that it has ended, and no answer means that Crewboard cannot be reached. The connection also counts as lost when a stream cannot be opened twice in a row or is silent for 10 seconds.
- **Ended session**: the tab goes to `/sign-in?ended`, which shows "Session ended" even when another tab's sign out has removed the cookie.
- **While lost**: the banner is shown, the script tries every 5 seconds, and adding and removing a repo are off.
- **Hidden tabs** close their stream and connect again when they become visible. A browser allows about six connections to one host, and each visible window holds one.
