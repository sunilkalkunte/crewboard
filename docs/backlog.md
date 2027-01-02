# Crewboard backlog

Built from `design/features.md`, with its numbers and order. Build one feature at a time, each at most 400 lines of production code.

**Risk** uses swfactory's two levels: `high` if the change is likely to touch authentication, payments, personal data, database migrations, infrastructure, `.github/` or `.claude/`, or to add a dependency; otherwise `low`.

**Control** says whether the feature waits for swfactory's control interface. **Gate** says whether swfactory's gate is likely to send it to you, and why. It is a prediction from the patterns in swfactory's `common.py` and the reviewer prompts.

- **Yes, by pattern**: a script rule fires on a file path or a changed line.
- **Likely, reviewer's judgement**: no rule need fire, but the security reviewer and approver are told to escalate this kind of change.

Any added line in `requirements.txt` or `pyproject.toml` sends a change to you. The migration rule matches only a `migrations/` or `alembic/` folder or a `.sql` file. The personal data rule does not match words such as `name` or `person`.

## Decisions

| # | Feature | Decision |
| --- | --- | --- |
| Q1 | F01 | Sign in with a local token on the Sign in screen. No username or password |
| Q2 | F01 | The person's name is `git config user.name` |
| Q3 | F02 | Bundle the IBM Plex font files (SIL Open Font License) |
| Q4 | F06 | Release 1 leaves out "+ New task", "Stop", "Approve" and "Merge" |
| Q5 | F07 | The banner says "Connection to Crewboard lost" |
| Q6 | F09, F10 | Crewboard may read `round-<n>/diff.patch` and `checks.json` |
| Q7 | F15 | Metrics shows first-round pass rate and escalation rate, as counts. Lead time is the median from spec approval to merge, and merges without `merged_at` are left out as "Data missing". The other two show "Data missing". A finished task has a `gate` event, dated by the latest one |
| Q8 | F06 | Four columns as drawn. Done reads "Holds merges swfactory has recorded. A merge made by hand stays in Waiting on you until swfactory records it." |
| Q9 | F06, F12 | Empty states say "Nothing needs you." and "Nothing is escalated." |
| Q10 | F03 | Crewboard may check that `.git` exists |
| Q11 | F15 | A task passes in a round if the round's local checks passed and no reviewer said "changes". "escalate" does not fail a round. A gate result with no recorded round is "Not recorded" and left out of the share |
| Q12 | F15 | Metrics keeps to counts also now that merges are partly recorded: "n of m" and the count by round, no percentage and no change from before. Lead time is the median from spec approval to merge, and merges without `merged_at` are left out as "Data missing" |
| Q13 | F15 | The empty and "too few" texts of Metrics count finished tasks, not merged ones |
| Q14 | F15 | A task's lead time starts at the latest usable `approval` at or before `merged_at`. A merged task without one is left out, and the card says how many |
| Q15 | F15 | The lead time card shows the median in hours and "Median of n merged tasks", also for few tasks, and "No data" only when no task is usable. The period stays that of the latest `gate` event. No change from the previous period and no split into agent time and waiting time |
| Q16 | F15 | The screen says how lead time is calculated, so that it is not a black box: always visible text on the card, the approval and merge times of each task in its list, and a note that "Finished" sets the period only. Other measures get no new text |
| Q17 | F13, F14 | On Audit and in its export the merge time replaces the recorded time and sets the order, for auto-merges and hand merges. Without `merged_at` the row keeps its recorded time and says "Merge time: Data missing". Task detail keeps the recorded time |
| Q18 | F13, F16 | `outcome` events are listed on Audit and Task detail as "Outcome". Using them in Metrics stays with F16 |
| Q19 | F05 | A `merged_at` that is not text refuses its line. Text that is not a usable time counts as missing |
| Q20 | F13, F15 | In `docs/swfactory-gaps.md` only the merge time in G1 and G11 was re-checked against swfactory 0.7.0, and its "Checked against" line says so |

## Release 1: watch and audit

### F01 App skeleton, localhost only, sign-in, cross-site protection
Screen: Sign in; all.
Risk: **high** · Control: no · Gate: **yes**, authentication and sessions.

F01 comes before F02, so it carries only the styles the Sign in screen needs. It provides sign out; F02 puts the name and "Sign out" in the header.

- AC-1: The server listens on 127.0.0.1 only and has no setting that changes this.
- AC-2: A request whose `Host` header is not `127.0.0.1` or `localhost` with the served port is refused.
- AC-3: Without a valid session, every page and endpoint except sign-in and static files redirects or returns 401.
- AC-4: A random token is created at each start and printed in the terminal, not through logging. It is printed only when the output is a terminal; if output is redirected, Crewboard does not start and says why. There is no username or password.
- AC-5: The token is sent only in the sign-in request body, is compared in constant time, and never appears in a URL, a log file or the repo.
- AC-6: The session cookie is HttpOnly and SameSite=Strict. A restart ends every old session.
- AC-7: The Sign in screen shows its five states as drawn: empty, signing in, wrong token, session ended and signed out. A request with no session cookie shows the empty form; one with an unknown cookie, as after a restart, shows "Session ended"; signing out clears the cookie and shows "Signed out". Since F07, a tab signed out from another tab is shown "Session ended", although its cookie is gone.
- AC-8: Signing out ends the session on the server. It is a protected POST, styled as the design's link.
- AC-9: A state-changing request without a valid cross-site token, or with a foreign `Origin`, is refused and changes nothing.
- AC-10: Responses carry a Content-Security-Policy that allows only Crewboard's own scripts and styles.
- AC-11: The person's name is read with `git config --global user.name` and shown escaped. With no name set, Crewboard does not start and says how to set it.

Known gaps in F01 as merged (PR #1). AC-12 and above are numbered in the F01 spec, not in this list.

- **Shared cookie (revisit before Release 2).** Browsers do not separate cookies by port, so another server on the same host name receives the session cookie and can use it until sign-out or restart.
- AC-15: a port held by another server on all addresses may not be reported as busy. The socket behaviour is confirmed on macOS; it was not tried with the app running.
- AC-10: malformed HTTP is answered by the server itself, without the Content-Security-Policy header.
- AC-14: port 80 is refused, because browsers leave `:80` out of `Host` and `Origin`.
- AC-7: a pasted value over about 4 KB gets a plain 400, not "Wrong token".
- AC-7: the script's behaviour, including "Sign in" being disabled while the field is empty, has no automated test.
- AC-12: `/sign-in?wrong` shows the form even when signed in.
- A space copied with the token gives "Wrong token".
- Closed in F06: responses lacked `X-Content-Type-Options: nosniff` and a `Referrer-Policy`. Both are now sent. The policy is `same-origin`, not `no-referrer`, because `no-referrer` makes browsers send `Origin: null` on form posts, which Crewboard refuses.
- "Session ended" and "Signed out" may not be announced by screen readers. Typing after a wrong token leaves `aria-describedby` pointing at the removed message. A very long name with no spaces can overflow a narrow screen.

### F02 Layout, navigation, themes, colors and components
Screen: Style sheet; the header on every screen.
Risk: **low** · Control: no · Gate: no. CSS counts toward the line limit, so this may need splitting.

- AC-1: Every page has the header with Board, Inbox, Audit, Metrics and Projects, the current one marked with `aria-current`.
- AC-2: The color tokens, type sizes, spacing, radii and components match the style sheet.
- AC-3: A button switches light and dark, and the choice survives a reload.
- AC-4: The five status chips each have a shape, a word and a color.
- AC-5: No page requests anything from another host. IBM Plex Sans and Mono are served locally, with their licence as a `.md` file.
- AC-6: A skip-to-content link and a visible focus ring are present.
- AC-7: The header shows the person's name and "Sign out".
- AC-8: "+ New task" is left out until F21.

### F03 Register and remove repos, first-run state
Screen: Projects; States "First run". Design gap: the add form, its errors and removing a repo are not drawn.
Risk: **high** · Control: no · Blocked by: nothing · Gate: **likely, reviewer's judgement** (database schema, person's name). By pattern only if the schema is in a `migrations/` folder or a `.sql` file.

- AC-1: With no repos, the first-run panel is shown.
- AC-2: Adding a path that holds a `.git` entry registers it, stored as its resolved path. Nothing inside `.git` is read.
- AC-3: A missing path, a non-repository and a duplicate are each refused with a message.
- AC-4: Removing a repo asks for confirmation and deletes only Crewboard's record.
- AC-5: Adding and removing are recorded with the person and time.
- AC-6: No file in the repository is created or changed.

### F04 Check swfactory setup and version for each repo
Screen: Projects; States "without swfactory", "too old", "too new".
Risk: **low** · Control: no · Blocked by: G8 for the version · Gate: no.

- AC-1: A repo without a readable `factory.config.json` shows "Setup needed" with the design's text.
- AC-2: "Check again" re-reads it.
- AC-3: Status or event files with an unknown format version show "Update Crewboard".
- AC-4: The installed swfactory version is shown as unknown. The too-old state is **not built** until G8 is closed.

### F05 Read status files and the event log safely
Screen: none. Design gap: no state for a broken file.
Risk: **high**, set in its spec, because this is the main trust boundary · Control: no · Gate: no.

- AC-1: Only the permitted paths are opened.
- AC-2: A symlink or id that leads outside the repo is refused.
- AC-3: A file over the size limit, or not a regular file, is refused.
- AC-4: Missing, empty, invalid and half-written files each give a named result without an error page.
- AC-5: A `version` other than 1 is refused and reported.
- AC-6: A broken event line is skipped and counted; the other lines are kept.
- AC-7: Unexpected types and unknown states are reported, not guessed.

Known gaps in F05 as merged (PR #5).

- Closed in F08: every line of `events.jsonl` was parsed on each call. Now only the newest 120,000 lines are, and older ones are counted as skipped. The setup and version check on Projects still looks at every line.
- A socket placed directly in `.factory` has no automated test.

### F06 Board with four columns, card details and empty state
Screen: Board; States "Empty board".
Risk: **high**, set in its spec, because it adds an untrusted read (`spec.md`), is the first screen to show repo content and changes `app/access.py` · Control: no · Blocked by: G6 (agent strip), G15 (medium risk) · Gate: no.

- AC-1: Tasks from every registered repo appear in the column given by the mapping in architecture.md.
- AC-2: A card shows state chip, age, title, id, repo, round and risk (low or high).
- AC-3: Each column heading shows its count.
- AC-4: With no tasks, the empty state is shown, saying "Nothing needs you." with no claim about the agents. Since F12 this is the Board's headline, shown whenever no task waits and everything could be read.
- AC-5: A task whose files cannot be read is shown as unreadable, not dropped.
- AC-6: Titles and other repo text are escaped.
- AC-7: A card opens Task detail.
- AC-8: The Done column reads "Holds merges swfactory has recorded. A merge made by hand stays in Waiting on you until swfactory records it."
- AC-9: No task action buttons (New task, Stop, Approve, Merge) are shown.

Carried over from F05: the Board calls the reader off the event loop and never reads the event log. The limit on event lines was built in F08.

### F07 Live updates, last updated time, lost connection
Screen: all; States "Lost connection".
Risk: **high**, set in its spec, because it changes the Content-Security-Policy in `app/access.py`, adds a long-lived signed-in route and a new way to reach "Session ended", and adds file watching to the reader, the main trust boundary · Control: no · Blocked by: nothing · Gate: **likely, reviewer's judgement** (authentication). It uses `EventSource` and the HTMX already pinned, so there is no new dependency.

The Board, Task detail (since F08), the spec view (since F11) and the Inbox (since F12) update in place. On every other signed-in page only the Inbox badge does (since F12). Projects keeps "Check again".

- AC-1: With the Board open in a visible tab, a change to a repo, task folder, `status.json` or `spec.md` that it is built from appears within 5 seconds without a reload.
- AC-2: The header of every signed-in page shows "Live" and the time since the last completed check, not since the last file change.
- AC-3: When Crewboard cannot be reached, the banner says "Connection to Crewboard lost.", with the time of the last data and "Retry now". Adding and removing a repo are off until the connection returns.
- AC-4: An update replaces the Board as one area, since F12 with its headline, and keeps focus and scroll positions. Task detail (F08), the spec view (F11) and the Inbox below its heading (F12) do the same. Other pages are never replaced, apart from the number in the Inbox badge, so typed text is kept.
- AC-5: The stream requires a signed-in session and ends with it. A tab whose session has ended goes to Sign in, which shows "Session ended".

### F08 Task detail: stage timeline and agent activity
Screen: Task detail.
Risk: **high**, set in its spec, because it changes `app/reader.py`, the main trust boundary, shows more untrusted repo content, and has in-place updates that largely only a person can confirm · Control: no · Blocked by: nothing for what was built. Live agent activity waits for G6, and whether a build still runs for G14 · Gate: no.

- AC-1: The header shows breadcrumb, repo, branch, title, state, risk, round and time in stage. The time counts from the event that began the stage.
- AC-2: The current stage comes from the state. The stages Spec, Build, Review n, Fix, Approver and Merge take what happened from events, with durations where both times are usable.
- AC-3: Activity lists that task's recorded events by role. No log lines are invented, and it says that the builder records none. Live agent activity waits for G6.
- AC-4: A task with no events still renders, and so does the header when the event log is refused.
- AC-5: Only the newest 120,000 lines of `events.jsonl` are parsed. Skipped and unusable lines are counted and shown.
- AC-6: The page updates in place, and keeps its last content with a note when the task can no longer be read.
- AC-7: The Done column's note and the documents say how hand merges are recorded.

"History" in the breadcrumb opens Audit filtered to the task (since F13).

### F09 Review verdicts, findings by file and line, check results
Screen: Task detail.
Risk: **high**, set in its spec, because it extends `app/reader.py`, the main trust boundary, to two more kinds of file, shows check output, which can contain secrets, and has in-place updates and a layout that only a person can confirm · Control: no · Blocked by: nothing for what was built. Saying "not required" waits for G20 · Gate: no.

- AC-1: Each reviewer's newest saved verdict is shown with its summary; one that is not for the current commit is labelled with its round and commit.
- AC-2: All findings of a shown verdict are listed with file, line, blocking or not, and message.
- AC-3: A reviewer with no file shows "no verdict saved". One whose newest file is refused shows "cannot be read", with the path and reason.
- AC-4: A "Checks" panel, which the design does not draw, shows each check of each round that is read, with its name, command, pass or fail, exit code and escaped output. The output starts closed, stays open through updates once opened, and is never stored or logged.
- AC-5: An earlier round shows only its finding count. Nothing claims the findings were fixed.
- AC-6: Only the 10 newest round folders are read, and the page says how many older ones were not.

### F10 Diff viewer
Screen: Task detail.
Risk: **high**, set in its spec, because it extends `app/reader.py`, the main trust boundary, to one more file, adds a parser for untrusted text, shows a diff, which can contain secrets, and has file choice, links, in-place updates and a layout that only a person can confirm · Control: no · Blocked by: nothing · Gate: no.

- AC-1: The newest `diff.patch` of the rounds read is shown with its round and commit. Its changed files are buttons, and one is shown at a time. A file or patch that is refused gives its path and reason, and no older diff.
- AC-2: Lines show old and new numbers and an added or removed sign, not color alone.
- AC-3: A finding of a verdict for the same commit is shown under its line, or above the file when the diff does not show that line. In "Review verdicts" it links to its file.
- AC-4: Diff text is escaped, and never stored or logged. Binary files and files of more than 1,500 diff lines are summarised. A patch over 10 MiB is not read.
- AC-5: The chosen file, the focus and the scroll positions stay through an update.

### F11 Spec view: acceptance criteria and risk level
Screen: Spec approval (view only).
Risk: **high**, set in its spec, because it extends `app/reader.py`, the main trust boundary, adds its own formatter that turns untrusted text into page markup, adds a signed-in route, is the screen specs will be approved from, and has a layout and in-place updates that only a person can confirm · Control: no · Blocked by: nothing for what was built. The files table and required verdicts wait for G9 · Gate: no.

- AC-1: A "Spec" link on Task detail opens a read-only page with the spec's title and the Board's status chip. It shows the requirement as "Your goal", the acceptance criteria with the spec's own numbering, and every other section. No text after the front matter is dropped.
- AC-2: The side column shows the risk level from the spec's front matter, says when `status.json` records another, and shows the Risk, Size and Open questions sections.
- AC-3: Paragraphs, subheadings, lists and inline code are formatted. Everything else appears as written. Text from the spec is escaped and never turned into raw HTML, a link or an image.
- AC-4: A section that is missing or empty is shown as such. A spec that is missing or refused gives its path and reason.
- AC-5: The page updates in place, and keeps its last content with a note when the task can no longer be read.
- AC-6: The files table and required verdicts are left out until G9 is closed.

### F12 "Needs you" list
Screen: Board, Inbox.
Risk: **high**, set in its spec, because it changes the header and the browser script of every signed-in page, including the add and remove forms, makes each of those pages read the registered repos, shows more untrusted repo text (`reasons`), and has focus, scroll and a layout that only a person can confirm · Control: no · Blocked by: nothing for what was built. Questions wait for G5 and F20 · Gate: no.

- AC-1: The Board's headline counts the tasks in `awaiting_approval`, `would_merge` or `needs_human`, and "Needs you now" lists them, longest waiting first, with what is needed. Neither says anything about agents.
- AC-2: A row for a spec to approve says "Review spec" and opens the spec view. The other rows say "Open task" and open Task detail.
- AC-3: The Inbox is a read-only list of the `needs_human` tasks, each with its age and every recorded reason, or "No reason recorded".
- AC-4: The Inbox's "Also waiting" line counts specs and merges, and each count opens the Board.
- AC-5: With no such task, the Inbox says "Nothing is escalated." and keeps the "Also waiting" line. With no repos it shows the first-run panel.
- AC-6: When something could not be read, the Board and the Inbox say that it is not counted, and no empty text claims more than Crewboard could read.
- AC-7: The Inbox link on every signed-in page shows the number of `needs_human` tasks, with an accessible name that says what it means, and no badge at zero.
- AC-8: The Board, the Inbox and the badge update in place. The badge replaces nothing else, so typed text is kept.

### F13 Audit timeline with filters and links from a task
Screen: Audit.
Risk: **high**, set in its spec, because it shows and filters people's names and puts a chosen name in the page address, shows more untrusted repo text and takes filter values from the address, touches `app/reader.py`, the main trust boundary, reads Crewboard's own database in a new way, and has a layout and focus that only a person can confirm · Control: no · Blocked by: nothing for what was built. Names for terminal actions wait for G7 · Gate: **likely, reviewer's judgement** (people's names).

- AC-1: Events from all registered repos and Crewboard's own adds and removes are shown newest first with time, event, task, who, model, commit and result. The newest 500 that match are shown, without paging.
- AC-2: Filters by repository, task, and person or agent combine over all records. "Apply" puts them in the page address; "Clear filters" resets them. A value that is not recognised is not applied, and the page says so.
- AC-3: The count "n of m events" and the time the page was read are shown, and an empty result says so. Verdicts that are logged twice are shown and counted once (P1).
- AC-4: A terminal action shows "person", never a guessed name, and is never mixed with a recorded name.
- AC-5: "History" on Task detail, the spec view and each Inbox entry opens this list filtered to that task.
- AC-6: A `spec_written` event by `session` reads "Spec file changed (by session)", with no claim about whether the content changed (G23).
- AC-7: A removed repo keeps its add and remove rows, marked "removed". Its events are not read.
- AC-8: A repo or event log that cannot be read, and lines that are not used, are reported whatever the filters are.

### F14 CSV export
Screen: Audit.
Risk: **high**, set in its spec, because it takes people's names and repo paths out of Crewboard into a file, puts untrusted repo text into a file that a spreadsheet may interpret, adds a route that sends the whole audit history, and has a layout, a download and behaviour in a spreadsheet that only a person can confirm · Control: no · Blocked by: nothing · Gate: **likely, reviewer's judgement** (it exports people's names).

- AC-1: "Export CSV" downloads exactly the filtered rows with a header row: every record that matches the applied filters, not only the 500 shown. With no match the file has the header row only.
- AC-2: The columns are time, event, task, repo, who, who_type, model, commit and result. Times are ISO 8601 with the UTC offset, and commits are in full.
- AC-3: A value beginning with `=`, `+`, `-`, `@`, tab, CR or LF gets a single quote in front of it, so that a spreadsheet does not run it in a file read as comma-separated.
- AC-4: Every field is quoted and quotes are doubled, so commas, quotes and newlines stay inside their field.
- AC-5: A filter that is not recognised gives a plain message and no file.
- AC-6: What cannot be read is left out without a mark in the file. The page still reports it.
- AC-7: The export needs a session, changes nothing and is not recorded.

### F15 Metrics: lead time and first-round pass rate
Screen: Metrics; States "no merged tasks", "too few tasks", "data missing", "last updated".
Risk: **high**, set in its spec, because this repository merges low risk changes on its own, its layout and the lost-connection line can only be confirmed by a person, it shows more untrusted repo text, and it touches the browser script of every signed-in page · Control: no · Blocked by: nothing · Gate: **yes**, "needs human". The checks by a person each give a reason, and the rule "tests or assertions were removed" may fire, because the tests that said Metrics is not built had to change.

- AC-1: One repository and a range of 30 days, 90 days or all time can be chosen.
- AC-2: First-round pass rate shows "n of m" and the count by round, with its definition. A task passes in a round if that is its last round, the latest local checks of the round passed and no reviewer's latest verdict asks for changes. A reviewer escalating does not count against a round. Rounds are the distinct commits checked between the latest `build_started` before the latest `gate` event and that event. A finished task without one is "not recorded" and left out.
- AC-3: Counts are shown, not percentages, and no change from the previous period. A finished task is one with a `gate` event, dated by the latest one.
- AC-4: Lead time is the median from spec approval to merge, and merges without `merged_at` are left out as "Data missing", with their number. The card says how it is calculated.
- AC-5: "See the tasks counted" lists them, for each of the two measures. The lead time list shows when each task was approved and merged.

### F16 Metrics: escalation rate, escaped defects and gate agreement
Screen: Metrics.
Risk: **low** · Control: no · **Blocked by G1, G11 (escaped defects, agreement)** · Gate: no.

- AC-1: Escalation rate counts finished tasks that had a "needs human" gate result or an escalate verdict.
- AC-2: Top reasons come from recorded `reasons`, and the card says where only the latest result's reasons are known.
- AC-3: Escaped defects and gate agreement show "Data missing" until recorded.
- AC-4: Nothing on the screen describes a person.

## Release 2: approve

Before the first action: decide what to do about the shared session cookie (see F01, known gaps).

All of these wait for the control interface.

### F17 Shared action handling
Screen: all; States "pending, then refused", "another session".
Risk: **high** · Control: **yes** · Blocked by: G16 · Gate: **yes, by pattern** if a file path contains `session` or `auth`; otherwise **likely, reviewer's judgement**.

- AC-1: A pending action disables its button and says "Waiting for swfactory".
- AC-2: A refusal shows swfactory's reason as given, escaped, and can be dismissed.
- AC-3: No reply shows "did not happen or unknown" and points to History.
- AC-4: A task held elsewhere shows holder and time, with actions off.
- AC-5: Every attempt is recorded with person and result.
- AC-6: An action cannot be sent twice.

### F18 Approve a spec
Screen: Spec approval.
Risk: **high** · Control: **yes** · Gate: **likely, reviewer's judgement** (records who approved). Design gap: the single "Approve and start" button.

- AC-1: Approving asks for confirmation naming task, repo and branch.
- AC-2: The approval goes through the control interface only.
- AC-3: A spec with open questions cannot be approved.
- AC-4: If the spec changed since the page was loaded, the person must read it again.

### F19 Send back a spec with a reason
Screen: Spec approval.
Risk: **high** · Control: **yes** · Gate: **likely, reviewer's judgement** (records who acted).

- AC-1: A reason is required.
- AC-2: It is sent through the control interface and recorded.
- AC-3: The design's sent-back state is shown only after swfactory accepts.

### F20 Answer a question
Screen: Inbox.
Risk: **high** · Control: **yes** · Blocked by: G5, G22 · Gate: **likely**, records who answered.

- AC-1: A question shows its context, the options and which is recommended.
- AC-2: Free text replaces the chosen option.
- AC-3: Keys 1 to 3 choose while focus is in the panel and not in the text box.
- AC-4: "Skip for now" moves to the next question.
- AC-5: The "All answered" state is shown when none remain.

## Release 3: run

F21 to F25 wait for the control interface. F26 waits in part, and F27 only for changing settings.

### F21 New task from a goal
Screen: New task.
Risk: **high** · Control: **yes** · Blocked by: G2, G5 · Gate: **likely**, records who started it.

- AC-1: An empty goal is refused with "Describe the goal first".
- AC-2: A registered repo is chosen and the start is confirmed.
- AC-3: The questions are shown with recommended answers and sent back.
- AC-4: The goal reaches swfactory word for word and is never put in a shell command by Crewboard.

### F22 Start a build
Screen: Task detail (and Spec approval's button).
Risk: **high** · Control: **yes** · Gate: **likely**.

- AC-1: Only an approved task offers it.
- AC-2: It asks for confirmation.
- AC-3: A refusal such as "worktree already exists" is shown.

### F23 Stop a build, with confirmation
Screen: Task detail.
Risk: **high** · Control: **yes** · Blocked by: G14 · Gate: **likely**.

- AC-1: The confirmation names the task, repo and branch and says work stays on the branch.
- AC-2: "Keep running" is the primary button.
- AC-3: "Stopped" appears only after swfactory confirms.
- AC-4: There is no single-key shortcut.

### F24 Merge review
Screen: Merge review.
Risk: **low** · Control: **yes**, as part of Release 3 (the view alone could be built earlier) · Blocked by: G9, G10, G20 · Gate: no. Likely to need splitting.

- AC-1: Shows gate result, recorded reasons, and "There is no override".
- AC-2: Shows each criterion with the approver's met flag and evidence.
- AC-3: Shows the saved verdicts with commit, local checks, CI separately, and production lines changed.
- AC-4: Nothing on the screen computes its own gate result.

### F25 Merge when the gate allows
Screen: Merge review.
Risk: **high** · Control: **yes** · Gate: **likely, reviewer's judgement** (records who merged and their answer).

- AC-1: Merge is off unless swfactory says it would merge.
- AC-2: Confirmation names task, repo and branches.
- AC-3: "Do you agree with the gate's result?" is optional and does not affect the merge.
- AC-4: Merging goes only through swfactory's merge script; a refusal is shown.
- AC-5: There is no single-key shortcut and no override.

### F26 Failure states
Screen: Board, Task detail; States "Agent failed", "Rate limit", "Escalated", "Checks failing".
Risk: **low** · Control: partly. Escalated and checks failing can be shown today · Blocked by: G13, G19, G21 · Gate: no.

- AC-1: Escalated tasks show reasons and findings by round.
- AC-2: Failed checks are named.
- AC-3: Agent failure and rate limit appear only when swfactory records them.
- AC-4: Retry, full log and resume are not shown until swfactory supports them.

### F27 Settings
Screen: Projects.
Risk: **low** · Control: no for read-only · Blocked by: G12, G18 for changing · Gate: no.

- AC-1: Commands, models per tier, reviewers, protected paths and limits are shown from `factory.config.json`.
- AC-2: Nothing is editable, and the page says to edit the file by hand.
- AC-3: Missing values show swfactory's fixed limits (400 lines, 3 rounds) labelled as defaults.

## Before release

### F28 Keyboard use, contrast, status never by color alone
Screen: all. Risk: **low** · Control: no · Gate: no.

- AC-1: Every action works by keyboard with visible focus.
- AC-2: `g b`, `g i`, `n`, `j`, `k` and `1` to `3` work as the style sheet lists, and not while typing.
- AC-3: Merge, send back and stop have no single-key shortcut.
- AC-4: Text pairs meet WCAG AA in both themes.
- AC-5: Every status has a shape and a word; changes are announced with `aria-live`.
- AC-6: Screens work on a narrow window.

### F29 Install steps, README and licence
Screen: none. Risk: **low** (high if packaging is added to `pyproject.toml`) · Control: no · Gate: no, unless dependencies change.

- AC-1: A new machine can install and start Crewboard from the README.
- AC-2: The README states what is read, what is stored and what Crewboard cannot do.
- AC-3: A licence file is present, with notices for HTMX and any bundled font.

## Coverage

Every screen, state and action in `design/project`, except the "Prototype only" controls. **None** means no feature delivers it.

### Header and shared parts

| Design element | Feature |
| --- | --- |
| Skip to content | F02 |
| Person's name | F01 (value), F02 (header) |
| "Sign out" | F01 (action), F02 (header) |
| Logo, navigation | F02 |
| Inbox badge | F12 |
| Live chip, updated age | F07 |
| Usage limit and reset time | **None** (G17) |
| Light and dark button | F02 |
| "+ New task" | F21 |
| Lost-connection banner, "Retry now" | F07 |
| Pending and "Refused by swfactory" panels | F17 |

### Sign in (`SignIn`)

| Design element | Feature |
| --- | --- |
| Token field, "Sign in" button, Enter key, terminal hint | F01 |
| Empty, signing in, wrong token | F01 |
| Session ended, signed out | F01 |
| "Signed in" panel with "Open the board (prototype)" | Not built: the app goes to the board |

### Board (`Main`)

| Design element | Feature |
| --- | --- |
| Headline counting what needs you and agents working | F12; "agents working" is **None** (G6) |
| "Needs you now", Answer, Review spec, Review merge | F12, with "Review spec" and "Open task"; answering is F20 and "Review merge" is F24 |
| "What each agent is doing" strip | **None** (G6) |
| "Ready to merge" panel, "Review and merge" | **None** by name; nearest F24 |
| "Stopped" panel, "Decide what happens" | **None** by name; nearest F26 and F20 |
| Four columns, cards, counts | F06 |
| Card opens a task | F06 |

### New task (`NewTask`)

| Design element | Feature |
| --- | --- |
| Goal, repository picker, empty-goal error | F21 |
| Start confirmation, Cancel | F21 |
| Lead's questions, "Send answers", "Lead writing" | F21 |

### Spec approval (`Spec`)

| Design element | Feature |
| --- | --- |
| Breadcrumb, History link | F11, F13 |
| Status chip: needs approval, approved, sent back | F11, F18, F19 |
| Goal, acceptance criteria, risk | F11 |
| Files likely to change and escalation rules | F11, blocked (G9) |
| Required verdicts, line estimate | F11; required verdicts blocked (G9) |
| "Approve spec and start building", confirmation | F18 and F22 |
| Note and "Send back" | F19 |
| "Back to board" | F11 |

### Task detail (`Task`)

| Design element | Feature |
| --- | --- |
| Header, History link | F08, F13 |
| "Stop task", confirmation, "Keep running", "Stopped by you" | F23 |
| Stage timeline | F08 |
| Live activity | F08 (recorded events only); live agent activity blocked (G6) |
| Review verdicts, findings, earlier rounds | F09 |
| Check results (not drawn) | F09 |
| Finding opens its file | F10 |
| Changed files, diff, inline reviewer note | F10 |

### Inbox (`Inbox`)

| Design element | Feature |
| --- | --- |
| Question queue | F20 |
| "Also waiting: spec and merge" | F12 |
| Question, context, code, options, Recommended | F20 |
| Free-text reply, "Send", keys 1 to 3 | F20, F28 |
| "Skip for now" | F20 |
| Escalation choices: new task, take over, abandon | **None** (G22); F20 covers answering only |
| "History of this task" | F13, as "History" on each Inbox entry. There is no question panel yet (F20) |
| "All answered" | F20 |

### Merge review (`Merge`)

| Design element | Feature |
| --- | --- |
| Breadcrumb, History, status chip | F24. The link waits for this screen; the page it opens is built (F13) |
| Gate result and reasons | F24 |
| Gate conditions table | F24, blocked (G10) |
| Acceptance criteria and evidence | F24 |
| Required verdicts, local checks, CI | F24 |
| Production lines changed, per-file counts | F24; per-file from `diff.patch` |
| "Merge into main", confirmation, Cancel | F25 |
| Agreement question | F25 |
| Reason and "Send back" to the Builder | **None**. F19 covers specs only |
| Merged and sent-back results | F25; sent back **None** |

### Audit

| Design element | Feature |
| --- | --- |
| Filters, clear, count, table, empty result | F13, with an "Apply" button |
| Task button filters the list | F13 |
| "Export CSV" | F14 |
| CSV preview | Not built: the design says the real app downloads the file |

### Metrics

| Design element | Feature |
| --- | --- |
| Repository and range pickers, summary, last updated | F15 |
| Lead time, first-round pass rate | F15 |
| Escalation rate, escaped defects, gate agreement | F16 |
| Change from the previous period | Not built by F15. F16 |
| Agent time and waiting time in lead time | **None**: a time per stage is not recorded (G11) |
| "See the tasks counted", "Close list" | F15, F16 |
| "Go to board" | F15 |

### Projects and settings (`Settings`)

| Design element | Feature |
| --- | --- |
| Repository list, "+ Add repository" | F03 |
| Installed version | F04, blocked (G8) |
| Commands, models, reviewers, protected paths, limits | F27 (read only) |
| "Save settings" | **None** until swfactory can change settings (G12) |
| Tasks at once, minutes per stage | **None** (G18) |

### States

| State | Feature |
| --- | --- |
| Sign in: empty, signing in, wrong token, session ended, signed out | F01 |
| First run | F03 |
| Empty board | F06, F12 (headline) |
| Agent working | F08, blocked (G6, G14) |
| Agent failed; Retry, View full log, Stop | F26, blocked (G13); Retry and full log **None** (G21) |
| Rate limit; Resume at a time, Change models | F26, blocked (G13); both buttons **None** (G21, G12) |
| Escalated to a human | F26 |
| Checks failing on merge review; "Send back to Builder" | F26, F24; send back **None** |
| Without swfactory | F04 |
| Version too old | F04, blocked (G8) |
| Version too new | F04, partly (file format only) |
| Pending, then refused | F17 |
| Another session | F17, blocked (G16) |
| Lost connection | F07 |
| Start refused | F22, F17 |
| Run refused | F22, F17 |
| CI values | F24 |
| Metrics: no merged tasks | F15, built as "No finished tasks yet" |
| Metrics: too few tasks | F15, F16 |
| Metrics: data missing | F15, F16 |
| Metrics: last updated, connection lost | F15, F07 |

### Style sheet (`Styles`)

| Design element | Feature |
| --- | --- |
| Colors, type, spacing, shape, components | F02 |
| Status shapes and words | F02, F28 |
| Keyboard list | F28 |
| HTMX notes | F07 |

### Design elements with no feature

| Element | Where | Note |
| --- | --- | --- |
| Usage limit and reset time | Header | G17 |
| "Agents working" in the headline | Board | G6 |
| "What each agent is doing" strip | Board | G6 |
| "Ready to merge" panel | Board | Nearest F24. F12 lists these tasks in "Needs you now" |
| "Stopped" panel | Board | Nearest F26, F20 |
| Escalation choices: new task, take over, abandon | Inbox | G22 |
| "Send back" to the Builder, and its result | Merge review; "Checks failing" state | F19 covers specs only |
| "Retry this step", "View full log" | "Agent failed" state | G21 |
| "Resume at a time" | "Rate limit" state | G21 |
| "Change models" | "Rate limit" state | G12 |
| "Save settings" | Settings | G12 |
| Tasks at once, minutes per stage | Settings | G18 |
| CSV preview panel | Audit | Prototype stand-in; F14 downloads the file |

### Features with no design

| Feature | What is missing |
| --- | --- |
| F01 (part) | No screen for a refused request |
| F03 (part) | No add form, error messages or remove control |
| F05 | No screen, and no state for a broken or unreadable file |
| F18 | No approve button on its own, without starting the build |
| F29 | No screen, as expected |
| Release 1 generally | No version of the screens without action buttons is drawn. Decided in Q4: leave them out |
