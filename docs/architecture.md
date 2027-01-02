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
| reader | The only code that reads a registered repo's files. Opens the permitted files, validates them, returns typed records or a named problem | F04, F05, F06, F08, F09, F10, F11, F13, F15 |
| views | Turns records into the Board's columns, the list of waiting tasks with its counts and wording | F06, F12 |
| detail | Turns one task's status, events, verdicts, checks and diff into the header, stages, activity, review verdicts, diff and check results of Task detail | F08, F09, F10 |
| audit | Turns the event logs of all registered repos and Crewboard's own actions into the rows, filters and notes of Audit, and into its CSV export | F13, F14 |
| metrics | Turns the event log of one registered repo into the period, the counts, the notes and the list of tasks of Metrics | F15 |
| spec | Turns one task's `spec.md` and status into the spec view: title, risk, sections and their formatting | F11 |
| live | Runs checks with the reader's `watch` and tells open pages over SSE that a check was completed, and whether the tasks may have changed | F07 |
| control | Calls swfactory's control interface and shows accepted or refused. Not started until swfactory ships it | F17 |

### Reader rules

- Only the paths listed in `CLAUDE.md`. A task id must match `[a-z0-9][a-z0-9-]*`, as swfactory requires.
- Open each folder and file one step at a time and follow no symbolic link, even one that stays inside the repo. A registered path that now goes through a link is refused. Never open anything under `.factory/<id>/worktree`.
- Read regular files only, up to a size limit.
- `status.json` and each event line carry `version`. Refuse a version other than `1` and say so. Verdict files and `checks.json` carry no version, so only their fields are checked. `diff.patch` has no version either, and is refused unless all of it can be parsed.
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

No page calls `records`. The spec view calls `task`; the Board, Task detail, Audit and Metrics have their own calls (below), which give the same records. All of them read the files afresh on every call.

| Call | Gives |
| --- | --- |
| `records(path)` | Every task (a status record, "missing" or a problem) and the event log, or one problem for the whole repository |
| `task(path, task_id)` | One task's status record, "missing" or a problem |

- A problem holds a path within the repo, a fixed reason and, for unexpected content, a field name. It never holds file content or a system error message.
- A `status.json` with a missing or wrongly typed field, or an unknown state, is refused as a whole. Extra fields are ignored.
- The event log keeps file order and identical lines. `merged_at` is the only field that a line may lack; one that is not text refuses the line. It skips a bad line and counts it as broken, unsupported version or unexpected content, and flags a half-written last line.
- Only the newest 120,000 lines of the event log are parsed on each call. Older lines are counted as skipped, and nothing is known about them. This still takes time, so a page must not call the reader on the event loop. A log over 10 MiB is refused. The setup and version check (F04) still looks at every line.
- `time` and `updated` are kept as text. All text in a record is still untrusted, including `pr`, `branch` and `commit`.

### Board, Task detail and Audit calls (F06, F08, F09, F10, F13, F15)

| Call | Gives |
| --- | --- |
| `board(path)` | Every task (a status record with its title, "missing" or a problem), or one problem for the whole repository |
| `titled_task(path, task_id)` | The same for one task |
| `task_events(path, task_id)` | The event log with the events of one task, "missing" or a problem. Its counts of skipped and unusable lines are of the whole log |
| `all_events(path)` | The event log with the events of every task, "missing" or a problem |
| `task_rounds(path, task_id)` | The verdicts and check results of one task's newest rounds, latest first, with the changed files of the newest diff, and the number of older round folders that were not opened, or one problem when the task folder cannot be opened or listed |

- The first two open only `status.json` and `spec.md`, and `spec.md` only when the status record is valid. They never open `events.jsonl`; `task_events` and `all_events` open nothing else. Task detail calls the first, and Audit the second, once for each registered repo. Metrics also calls `all_events`, for the chosen repo only, and `board(path)` for that repo while a list of its tasks is open, for the titles. The pages call them off the event loop, on every request. Since F12 every signed-in page calls `board(path)` for every registered repo, because its header shows a count, so each page reads every task's `status.json` and `spec.md`.
- `task_rounds` lists the task folder and opens the folders named `round-<n>`, with n a positive whole number without a leading zero: the 10 with the highest numbers. In each it opens only `security.json`, `code.json`, `ux.json` and `approver.json`, up to 1 MiB each, `checks.json`, up to 10 MiB, and at most one `diff.patch` (below). It opens nothing in `worktree`. Only Task detail calls it, off the event loop, on every request.
- A round folder with neither a verdict file nor `checks.json` is ignored. One that is a link, not a folder or cannot be opened gives its problem for each of its files.
- `diff.patch` is opened in one round only: the highest of those read that has something of that name, up to 10 MiB. A round folder that is refused counts as having one. When it is refused, the problem is given and no older diff is opened.
- A diff is parsed as `git diff` writes it, with the prefixes `a/` and `b/`. The line counts in a `@@` header decide where a hunk ends, and lines are split at newline characters only. Names that git quotes are decoded, and bytes that are not UTF-8 become replacement characters. Anything git would not write, such as an unknown line, a count that does not fit or a missing end, refuses the whole patch, so no file or line is dropped silently. An empty patch changes no files.
- The lines of a file are kept up to 1,500 added, removed and context lines. Above that, only its counts of added and removed lines are.
- Verdict files and `checks.json` carry no `version`. A verdict file needs `reviewer` (the same as its file name), `sha`, `verdict`, `summary` and `findings`; `checks.json` needs `sha`, `passed` and `results`. A file with a missing or wrong field is refused as a whole, with a problem that names the field. Extra fields are ignored, and so is `criteria` until F24.
- The title is the first line of `spec.md` that starts with `# `, after any front matter, cut to 200 characters. Without a usable title, the card shows the task id. That is not a problem to report.
- A task folder with no `status.json` is reported only if it holds something named `spec.md`, which is not opened.
- `app/views.py` places each task in its column, orders the cards and words the reasons.

The design draws no state for tasks that cannot be read, so it is decided here. A "Could not be read" section above the columns lists each such task (repo, task id, path within the repo, reason) and each repo that cannot be read at all (repo, path, reason). Its entries are in no column count and open nothing. The reasons are Crewboard's own fixed wording. The section is absent when there is nothing to list. While it is there, the Board also says under its headline "Some tasks could not be read and are not counted."

A card opens `/repos/<repo id>/tasks/<task id>`, with the registry's repo id, because task ids can repeat across repos. An unknown repo, or a task without a valid `status.json`, gives 404.

### What needs you (F12)

A waiting task has the state `awaiting_approval`, `would_merge` or `needs_human`. `app/views.py` lists them from the same `board(path)` result as the columns, and words them. The waiting order is longest ago first by `updated`; an unusable time comes last, and ties go by repo name, repo path and task id.

- **Headline**: the Board's heading is "1 thing needs you." or "<n> things need you.", with the number of waiting tasks. With none it is "Nothing needs you.", or "Nothing needs you in the tasks Crewboard could read." when something could not be read. It says nothing about agents (G6). With no repos it is "Board".
- **"Needs you now"** is a panel above the columns with one row for each waiting task: what is needed, task id, repo and title. It is absent when nothing waits. Recorded reasons are not shown there.

| `status.state` | What is needed | Link |
| --- | --- | --- |
| `awaiting_approval` | "Approve the spec (<risk> risk)", or "Approve the spec" without a recorded risk | "Review spec", to the spec view |
| `would_merge` | "Ready to merge" | "Open task", to Task detail |
| `needs_human` | "Needs human: check the task" | "Open task", to Task detail |

- **Inbox** (`/inbox`) is a read-only list of the `needs_human` tasks, in the waiting order, with title, task id, repo, age, a link to Task detail, a "History" link to Audit filtered to the task (F13) and every string in `reasons`, or "No reason recorded". Reasons are escaped and never stored or logged. It has no question panel or answer (G5, F20).
- **"Also waiting"** below the list counts the `awaiting_approval` tasks as specs and the `would_merge` tasks as merges. Each count links to the Board.
- **Inbox states**: with no `needs_human` task it says "Nothing is escalated.", or "Nothing is escalated in the tasks Crewboard could read." when something could not be read. In that case it also says that some tasks are not counted, with a link to the Board. With no repos it shows the first-run panel only.
- **Badge**: the Inbox link in the header of every signed-in page shows the number of `needs_human` tasks, and its accessible name says what the number means. There is no badge at zero. Tasks that cannot be read are not counted.
- `GET /inbox/count` gives an open page that number and accessible name as JSON, and nothing else. It requires a session, like every page.

The design's agent strip, "Ready to merge" and "Stopped" panels are not built.

### Task detail (F08, F09, F10)

`app/detail.py` builds the page from `titled_task`, `task_events` and `task_rounds`. The page shows a breadcrumb, a header, the stages, an "Activity" panel, which takes the place of the design's "Live activity" (G6), and the "Review verdicts", "Diff" and "Checks" panels. It has no actions. "History" in the breadcrumb opens Audit filtered to the task (F13).

- **State and events**: the current stage comes from the state in `status.json`. Events supply only what happened in each stage and when. The round in the header comes from `status.json` and the Review stages from events, so the two may differ while checks run. Neither is corrected from the other.
- **Time in stage** counts from the event that began the current stage, not from `updated`. It is unknown when that event is missing or its time is unusable, and it is left out when no stage is current or the task is merged.
- **Rounds** are the distinct commits of the `checks_started` events after the latest `build_started`. A `gate` event does not end one.
- **Chips**: "Done" and "Not recorded" come before the current stage, "Next" and "Later" after it. A Review whose latest checks failed says "Checks failed", also after later rounds. An approver verdict counts only in the latest round.
- **Durations** need two usable times: valid, with a time zone, not in year 1 or 9999, and in order. The approver has none, because its start is not recorded. A hand merge has none, because Task detail uses the recorded time of an event, which for a hand merge is when swfactory noticed it. It does not show `merged_at`.
- **Activity** lists the task's events by role, in log order and in the local time of the computer. It shows a verdict that is logged twice in one round once (P1). It says that the builder records no events.
- **No events**: the stages come from the state alone, and the page says that no events are recorded.
- **A refused event log**: the header is still shown, and the page gives the path and the reason instead of stages and activity. The three panels below are still shown.
- **Skipped or unusable lines** are shown as counts, worded as being about the repository's event log, because it cannot be told which task they belong to.
- **Review verdicts** always lists security, code, ux and approver, each with the verdict file of the highest round that has one: its verdict, summary and all findings. A verdict that is not for `status.commit` is labelled with its round and commit. Without a file it says "no verdict saved", because it cannot be told whether the review was not required or has not run (G20). When the newest file is refused, it says "cannot be read" and shows no older verdict instead.
- **Earlier rounds** have one line each with the number of findings in their readable verdict files. Nothing says that findings were fixed.
- **Diff** shows the diff of the newest round that has one, beside "Review verdicts". Its heading gives the round and the commit, which is the `sha` in the `checks.json` of the same round. Without a usable one it says "commit unknown", and the diff has no findings or links. A refused patch gives its path and reason, and no older diff is shown.
- **Files in the diff** are buttons in patch order, and one file is shown at a time, the first by default. A file of more than 1,500 diff lines shows only its counts of added and removed lines, a binary file says "binary", and one without lines says "No lines changed."
- **Findings in the diff** are those of the verdicts shown in "Review verdicts" whose `sha` is the diff's commit, and whose `file` is exactly the new path of a file, or the old path of a deleted one. A finding is shown under the line with its new number. If the diff does not show that line, it is in a note above the file. In "Review verdicts" it links to its file. All other findings stay only there. When a path is listed as deleted and as added, its findings belong to the added entry.
- **Ids in the diff** are made from a hash of the path, so they hold no text from the repo and stay the same when the files change order. When a path is listed twice, the entry that takes the findings has the plain id, and the other one also gets a number.
- The diff can hold secrets, so it is shown escaped and never stored or logged.
- **Checks** is not in the design. It is below the other two panels. It lists every check of every round that was read, latest first, with its name, command, pass or fail, and exit code. The output is behind a disclosure that starts closed. It can hold secrets, so it is shown escaped and never stored or logged. Terminal colour codes are removed. swfactory keeps only the end of a long output, and the panel says so.
- **What cannot be read** in a round is shown with its path and reason, and the rest of the page still shows. All three panels say how many older round folders were not read. If the task folder cannot be listed, all three give its path and reason, and each reviewer says "cannot be read".

### Spec view (F11)

`/repos/<repo id>/tasks/<task id>/spec` shows a task's whole spec, read only. A "Spec" link on Task detail opens it, for a task in every state. It follows the design's Spec approval screen, without its actions (F18, F19, F22), the files table and the required verdicts (G9). "History" in the breadcrumb opens Audit filtered to the task (F13), also when the spec cannot be shown. `app/spec.py` builds it. An unknown repo, or a task without a valid `status.json`, gives 404.

| Call | Gives |
| --- | --- |
| `task_spec(path, task_id)` | The whole text of one task's `spec.md`, "missing" or a problem |

- **Reading**: `task_spec` follows the reader rules above and reads up to 1 MiB (1,048,576 bytes). Besides an empty file, it refuses one that is not valid UTF-8. The page calls it and `task(path, task_id)` off the event loop, on every request, and opens only `status.json` and `spec.md`.
- **Status** comes from `status.json`, with the Board's label. The `status` in the front matter is not shown.
- **Risk** comes from the front matter of `spec.md`, which starts with `---` on the first line and ends at the next `---` line. It needs exactly one `risk:` line, with `low` or `high`. Otherwise the page says "Risk not recorded in spec.md". When `status.json` records a risk that differs, the page says which. Neither is corrected from the other.
- **Title**: the first line that starts with `# `, after the front matter, outside a fenced block and before the first `## ` heading, in full. Otherwise it is the task id. The Board and Task detail keep their own rule (above), so the titles can differ.
- **Main column**: Requirement (as "Your goal"), Acceptance criteria, Summary, Out of scope, UI and Decisions, then every other section in file order. Text above the first section comes first.
- **Side column**: the risk level with the Risk section, Size, Open questions, and "Back to board".
- **Section names** are matched exactly, apart from trailing spaces. A section that is missing or empty says so. One that appears more than once shows every occurrence. No text after the front matter is dropped. Front matter that never ends is shown as text, and the sections after it are still placed.
- **Formatting**: paragraphs with their line breaks, subheadings from `###` down, bulleted and numbered lists, and inline code between single backticks on one line. An item is nested when it is indented by at least 2 more than the one above it, up to 10 levels; deeper items are shown at level 10. Numbers are shown as written. Everything else, such as tables, fenced blocks, links, images and HTML, appears as written. Tables and fenced blocks are in a fixed-width font. A `## ` line in a fenced block starts no section, and a fence that is never closed runs to the end of the file.
- **Safety**: `app/spec.py` gives plain text and fixed element names, and the template escapes all text. No text from the spec becomes a link, an image or part of an element id, and none is stored or logged.
- **A spec that cannot be used** is missing, a link, not a regular file, over the limit, unreadable, empty or not valid UTF-8. The page then shows the breadcrumb, the task id as heading, the status, the path and a fixed reason, with no sections and no risk.
- **Live updates**: the page is replaced in place like Task detail (see [In the browser](#in-the-browser)).

### Audit (F13, F14)

`/audit` shows one history of the events of every registered repo and Crewboard's own actions. `app/audit.py` builds it from `all_events` and the `actions` table, off the event loop, on every request. It follows the design's Audit screen, with "Export CSV" (below) but without its CSV preview panel, and with an "Apply" button, the date in each row and the time at which the page was read.

- **Records**: one for each event, and one for each recorded add or remove of a repo ("Added repository", "Removed repository"). An event has Task detail's label, except that `spec_written` by `session` reads "Spec file changed (by session)" (G23). A `merge` event with the result `merged` has its `merged_at` as its time, if that is usable by Task detail's rule. Without one it keeps its recorded time and says "Merge time: Data missing", and a hand merge then also says that its time is when swfactory noticed it. An `outcome` event reads "Outcome", with its recorded result and always the neutral chip; every one is shown. The page says that the model is the one the config asked for.
- **Who**: `person` is shown as "person", type "terminal", because the log holds no name (G7). Reviewers and the spec writer are agents; `session`, `checks`, `gate` and `publish` are the system. Crewboard's own actions show the recorded name.
- **Order**: newest first, by the moment and not by the text. A merge is placed by the time it shows, so by its merge time if it has one, also for the limit. Records whose time is unusable by Task detail's rule come last, with the recorded text. Equal times go by repo name, repo path and repo id, then events before Crewboard's actions, and within each of these the one written later first.
- **Duplicates**: a verdict that one build of a task repeats is shown and counted once, with the earliest time (P1). Task detail uses the same function, `once` in `app/detail.py`. No other events are merged.
- **Limit**: the newest 500 records that match are shown, without paging. The filters and the count "n of m events" cover every record that was read.
- **Filters**: Repository, Task, and Person or agent are an ordinary form, and the choices are in the address: `repo=<repo id>`, `task=<repo id>-<task id>`, and `who=actor:<actor>` or `who=name:<recorded name>`, so that a person named like an actor is not mixed up with it. They combine. A valid task id of a registered repo is accepted also without events. Any other unknown value is not applied, and the page says so without repeating it. The task id in a row sets the Task filter and keeps the others.
- **Repo labels**: the name, with the path when two repos on the page share a name. A removed repo is marked "removed", with the date and time when another one had the same path.
- **Removed repos** keep their add and remove rows. Their events are not read. A repo that is added again is a separate one, and the events at that path belong to the new one only.
- **States**: with no registered repo and no action, the first-run panel. A repo whose folder or event log cannot be read is under "Could not be read" with the path and a fixed reason; a missing log is not a problem. Unusable and skipped lines are counted for each repo. These notes do not depend on the filters. With no matching row it says "No events match these filters.", with "in what Crewboard could read" added when there is such a note.
- **Safety**: all text is escaped, and only a valid task id becomes part of a link. Nothing read from a repo is stored or logged. A chosen name is in the address, so it stays in the browser's history.
- **"History" links** open the page with the Task filter set: in the breadcrumb of Task detail and of the spec view, and on each Inbox entry.
- The page is not updated in place; a reload shows new events.

**CSV export (F14).** "Export CSV" is a link to `/audit/export` with the filters that are applied to the page. It downloads `crewboard-audit.csv`. `export` in `app/audit.py` builds it off the event loop from a fresh read, with the same records, filters, order and duplicate rule as the page. It opens no file in a repo other than `events.jsonl`.

- **Rows**: every matching record, without the limit of 500. With no matching record the file has the header row only.
- **Columns**: `time,event,task,repo,who,who_type,model,commit,result`. `time` is the time the page shows, so the merge time of a merge that has one, as ISO 8601 in local time with its UTC offset, or the recorded text if it is unusable. `task` is the id as recorded, and empty for Crewboard's own actions. `commit` is the full recorded commit. `event`, `repo`, `who`, `who_type` and `result` have the text of the page; a merge without a merge time is "Merge (merge time: Data missing)", and a hand merge without one "Merge (time is when swfactory noticed it) (merge time: Data missing)". What is absent is an empty field.
- **Format**: UTF-8 with a byte order mark, and CR LF after each row. The header is not quoted. Every other field is in double quotes, with a double quote inside it doubled.
- **Neutralising**: a value that begins with `=`, `+`, `-`, `@`, tab, CR or LF gets a single quote in front of it, in every column, so that a spreadsheet does not run it as a formula. This is meant for a file that is read as comma-separated.
- **Unrecognised filter**: refused with status 400 and a plain message that repeats nothing from the address. No file is produced, so an export never holds more than was asked for.
- **Unreadable data** is left out without a mark in the file. Only the page reports it.
- **Not recorded**: an export changes nothing, and Crewboard keeps no record of who exported or when.

### Metrics (F15)

`/metrics` shows the lead time of one registered repo, as a median, and its first-round pass rate, as counts. `app/metrics.py` builds it from `all_events`, off the event loop, on every request. It follows the design's Metrics screen, with an "Apply" button, without percentages, a change from the previous period or a split of lead time into agent time and waiting time, and with "finished" where the design counts merged tasks. The other three cards wait for F16.

Every term is taken from the events of a valid task id, in log order:

- **Finished task**: one with a `gate` event, dated by the latest one.
- **Rounds**: the distinct commits of the `checks_started` events between the latest `build_started` before that `gate` event (or the start of the log) and that `gate` event, in the order first seen. An event without a commit makes no round, unlike on Task detail.
- **Passed in round N**: N is the last round, its latest `checks_finished` has the result `passed`, and no reviewer's latest verdict for its commit is `changes`. `escalate` does not fail a round. A repeated verdict line (P1) changes nothing.
- **Did not pass**: it has a round and did not pass in the last one. **Not recorded**: it has no round. It is left out of "n of m", and the card says how many are.
- **Merged task**: a finished task whose latest `merge` event has the result `merged`. Its **merge time** is the `merged_at` of that event, if it is usable by Task detail's rule.
- **Approval time**: the time of the latest `approval` event whose time is usable and at or before the merge time.
- **Lead time of a task**: merge time minus approval time. `outcome` events are not used (F16).

What the page does with them:

- **Choices**: `repo=<repo id>` and `range=30`, `90` or `all` in the address. The default is the first repo by name and 30 days. A value that is not recognised is not applied, and the page says so without repeating it.
- **Period**: today and the 29 or 89 days before, in local time. A `gate` time that is unusable by Task detail's rule counts in "All time" only, and so does one in the future. Every range says how many times are unusable.
- **Lists**: one is open at a time, and both show the newest finished task first. `list=open` in the address shows the finished tasks of the period with their rounds, those left out included. The outcome is "Merged" if the task's latest `merge` event says `merged`, and otherwise "No merge recorded", because a hand merge may not have been noticed yet (G1). `list=lead` shows only the tasks counted in the lead time, with the columns Approved, Merged and Lead time, which are the two times it is calculated from and their difference. A note with that list says that lead time runs from Approved to Merged, and that Finished, the time of the latest gate result, decides the period and does not end the lead time. Without a counted task, `list=lead` shows no list. Titles are those of the Board.
- **Lead time**: the median of the merged tasks of the period that have a lead time, in hours with one decimal, also with fewer than 10 tasks. An even number gives the mean of the two middle values, taken before rounding. The period goes by the `gate` time, as for all tasks, and not by the merge time. Merged tasks without a merge time are counted as "Data missing, left out", and those with one but without an approval time as "No approval time recorded, left out". With no counted task the card says "No data" and "Data missing".
- **How lead time is calculated** is always visible text on the card, with and without data: each task's time starts at the latest approval of its spec at or before the merge and ends at the merge time that GitHub reported, and lead time is the median of these times.
- **States**: with no registered repo, the first-run panel. With no finished task in the repo, also without an event log, "No finished tasks yet" and no cards. With none in the period, "No finished tasks in this period." With 1 to 9, "Too few tasks". A folder or log that cannot be read is shown with its path and a fixed reason, without cards or a number of tasks. Unusable and skipped lines are counted, and the two empty texts then end with "in what Crewboard could read."
- **What is read**: `events.jsonl` of the chosen repo. While a list is open, also the `status.json` and `spec.md` of every task of that repo, through `board(path)`, for the titles. Everything is escaped, and nothing is stored or logged. No name of a person is shown from the events.
- The page is not updated in place; a reload shows new events.

## Data model

Files in the repos are the source of truth for tasks. Crewboard does not copy them into its database; it reads them when asked.

### SQLite

| Table | Columns | Added by |
| --- | --- | --- |
| `repos` | id, name, path (resolved, unique), added_at, added_by | F03 |
| `actions` | id, at, person, action, repo_id, repo_name, repo_path, result | F03 (register, remove). `task_id` and `reason` come with the actions that need them, F18 onwards |

The schema version is kept in `PRAGMA user_version`.

The database is `~/.crewboard/crewboard.db`, readable only by the user who runs Crewboard. The environment variable `CREWBOARD_DATA_DIR` moves the folder; tests use it to stay away from real data. The database lives outside every registered repo, so a repo that contains its folder is refused.

Each action record keeps the repo's name and path, so Audit can still name a removed repo. Repo ids are never reused. Only successful adds and removes are recorded, not refused attempts.

### Registering and removing repos

The design does not draw these, so they are decided here.

- "+ Add repository" on Projects leads to a labelled path field, which takes an absolute path or one starting with `~`.
- A missing path, a path that is not a Git repository and an already registered repo are reported next to the field, and the typed path is kept.
- Each repo has a "Remove" control that opens a separate confirmation page. It names the repo and path, says that no files are deleted, and offers Cancel and Remove.
- These are plain forms, with no new JavaScript.

While no repo is registered, Board (`/`), Inbox, Metrics and Projects show the design's first-run panel, and so does Audit while there is also no recorded action. Its heading, first paragraph and step 1 are as drawn. Steps 2 and 3 read "Check its test command in factory.config.json" and "Set the protected paths in factory.config.json", because Crewboard cannot do either. "Choose a repository" leads to the add field on Projects.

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
| Event | `.factory/events.jsonl` | version, time, task, actor, model, commit, action (`merge` and `outcome` included), result, merged_at (only on some `merge` events) |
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

- **Done** holds the merges that swfactory has recorded: its own, and those made by hand once its `sync.py` has noticed them (G1, partly filled). Until then a task merged by hand stays in **Waiting on you**.
- A change that is escalated or high risk is merged by hand, so it reaches Done only when that merge is recorded.
- A state is the last thing recorded. A stopped or crashed build keeps showing `building` or `checking`, so cards show the age of `updated` (G14).
- There is no task before its spec exists, so a queued goal cannot be shown (G2).

### Screens

| Screen | Data | Actions | What is missing |
| --- | --- | --- | --- |
| Sign in | Crewboard's token and session | Sign in, sign out | Nothing |
| Board | status.json of every task; title from spec.md; repo name from the registry. Headline and "Needs you now": the waiting tasks (F12) | Open a task, review a spec | Hand merges in Done before swfactory records them, agent strip, "Medium" risk (G1, G6, G15) |
| Task detail | status.json, title from spec.md, that task's events (F08); verdicts and checks of the newest rounds (F09); the newest `diff.patch` (F10) | Open Audit for the task (F13). Start, stop (Release 3) | Live agent activity (G6), whether a build still runs (G14) |
| Spec approval | spec.md, status.json. The view is built (F11) | Open Audit for the task (F13). Approve, send back (Release 2) | Files likely to change, required verdicts (G9) |
| Inbox | List and badge: `needs_human`, with the recorded reasons. "Also waiting": `awaiting_approval` and `would_merge`. The list is built (F12) | Open a task, or Audit for it (F13). Answer (Release 2) | Questions (G5) |
| Merge review | spec.md, status.json, approver.json and other verdicts, factory.config.json | Merge, send back (Release 3) | Gate conditions, merge (G10) |
| Audit | events.jsonl of every repo, plus Crewboard's `actions`. The list (F13) and the export (F14) are built, with the merge time of a merge that has one and with `outcome` events | Filter, export as CSV | Names of people behind terminal actions, hand merges before swfactory records them, the merge time of merges recorded without `merged_at` (G1, G7) |
| Metrics | events.jsonl of one repo; titles from spec.md. Lead time, as a median, and the first-round pass rate, as counts, are built, each with its list of tasks (F15) | Choose a repo and a range, list the tasks counted | The merge time of merges recorded without `merged_at`, other metrics fields (G1, G11). Escalation rate, escaped defects and gate agreement (F16) |
| Projects | Registry, factory.config.json | Add, remove, check again | Installed version, changing settings (G8, G12) |
| New task | Registry | Start a task (Release 3) | Control interface |

### Reading events correctly

- Stages on Task detail are inferred: `spec_written` and `approval` (Spec), `build_started` (Build), `checks_started` through `verdict` (Review n, counted by the distinct commits of `checks_started` events), the gap to the next `checks_started` (Fix), the `approver` verdict, then `gate`.
- The builder writes no event of its own. `model` is the model the config asks for, not one confirmed to have run.
- The approval hook runs while the spec still says `draft`. Expect `approval` by `person`, result `recorded`, with status still `awaiting_approval`, followed by `spec_written` by `session` when the skill changes the status line. A real edit after approval, which voids it, writes the same event, and the log cannot tell the two apart (G23). Audit says "Spec file changed (by session)" for both.
- A `merge` event by `publish` has the result `merged` or `not merged`. One by `person` has the result `merged` and records a merge made by hand. `time` is when swfactory recorded the event, which for a hand merge is when it noticed the merge. `merged_at` is when GitHub says the pull request was merged. It is absent before swfactory 0.7.0 and when GitHub gave no time. One that is not a usable time counts as absent, and `time` never takes its place as the merge time. After `not merged` the state stays `would_merge`, and the reasons are not saved.
- An `outcome` event holds what a person said about a merged change, such as `fine`, `fix` or `reverted`. A later one replaces an earlier one, but the log keeps both. Audit and Task detail list them. They change no stage and no number on Metrics.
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
- It does not look at `events.jsonl`, `round-<n>` or `worktree`. swfactory writes `status.json` with every event, so Task detail learns of a new event from that. It also writes verdict files, `checks.json` and `diff.patch` before it rewrites `status.json`, so the same holds for verdicts, check results and the diff.
- A repo that cannot be read gives a problem, as with `board(path)`. That is a result like any other.

A **check** is one pass over the registered repos and `watch` for each of them. It runs off the event loop, 2 seconds after the previous one, and only while a stream is open. All streams share a check that is running, so one that hangs holds one thread.

### Stream

`GET /live` is an SSE stream and requires a session, like every page. Its events hold one fixed word and nothing from a repo:

| Event | Means |
| --- | --- |
| `changed` | A check was completed, and the badge, the Board, the Inbox, Task detail or the spec view may differ. The first completed check of a stream always counts as a change |
| `same` | A check was completed, and nothing changed |
| `waiting` | A check is still running or has failed. Crewboard is there, but the data gets older |

An event is due at most 3 seconds after the previous one. The stream ends when its session ends or Crewboard is stopping, so Ctrl+C does not wait for open tabs.

### In the browser

`app/static/live.js` runs on every signed-in page. It uses the browser's `EventSource`, not HTMX's SSE extension, which is not in the pinned file.

- **Data age**: the time since the browser last heard of a completed check. It is not the time since the last file change. A slow or failed check lets it grow without the connection counting as lost.
- **Badge**: on every signed-in page the script fetches `/inbox/count` with plain `fetch`, on `changed`, soon after each connection and once a minute. It changes only the number and the accessible name of the Inbox link, which stays in place and keeps the focus. It does not wait for the page's own area. A redirect to Sign in is not followed. After a failed fetch the last number stays, and the fetch is tried again after 5 seconds.
- **Board**: replaced as one area, `#board`, which is everything below the app header: the headline, the "Needs you now" panel and the columns together. HTMX fetches `/` and swaps that area on `changed`, soon after each connection, and once a minute so that card ages move. Focus returns to the same card, row link or region by its `id`, or goes to the main content if that is gone. The scroll positions are put back. A response that is not the Board is never swapped in, and the fetch is tried again after 5 seconds.
- **Inbox**: replaced in the same way as one area, `#inbox`, which is everything below its heading, also between the first-run panel, the empty text and the list. HTMX fetches `/inbox`.
- **Task detail**: replaced in the same way as one area, `#task`, which is everything below the app header. A check output that was opened stays open. The chosen file of the diff stays chosen, with its sideways scroll position, and the first file is shown if it is gone. HTMX fetches the page's own address. If the fetch falls between swfactory's write of `status.json` and its append to the event log, the event appears at the next refresh, within 65 seconds. If the task can no longer be read (404), the last content stays with a note that says so, until a later fetch succeeds.
- **Spec view**: replaced in the same way as one area, `#spec`, which is everything below the app header, also when the spec becomes unreadable or readable again. A task that can no longer be read (404) is handled as on Task detail.
- **File choice**: a file button, or a finding's link, shows one file of the diff and hides the others, which are all in the page. A link also brings the panel into view and focuses the file's button. The choice is kept in the page only, not in the address or browser storage.
- **Other pages** (Projects, the add and remove forms, Audit and Metrics) are never replaced, so typed text and filter choices that are not applied are safe. Only their badge changes, and that does not repeat the setup check on Projects. The design's note to swap one card or panel at a time is met by these four areas, because none holds a field to type in.
- **HTMX** is loaded on the Board, the Inbox, Task detail and the spec view only, with eval, script tags, its injected styles and its history turned off. It keeps only the path of the page, `/`, `/inbox`, `/repos/<repo id>/tasks/<task id>` or `/repos/<repo id>/tasks/<task id>/spec`, in the tab's session storage.
- **Lost connection or ended session**: `EventSource` cannot tell these apart. Before each connection the script asks for `/sign-in` without following a redirect. A redirect means that the session is valid, the form means that it has ended, and no answer means that Crewboard cannot be reached. The connection also counts as lost when a stream cannot be opened twice in a row or is silent for 10 seconds.
- **Ended session**: the tab goes to `/sign-in?ended`, which shows "Session ended" even when another tab's sign out has removed the cookie.
- **While lost**: the banner is shown, the script tries every 5 seconds, and adding and removing a repo are off. "Apply" on Audit and Metrics still works, because it changes nothing. On Metrics, the line "Metrics last updated" also says "Connection lost, so they may be out of date." The page holds that sentence hidden, and the script shows it and hides it again when the connection returns.
- **Hidden tabs** close their stream and connect again when they become visible. A browser allows about six connections to one host, and each visible window holds one.
