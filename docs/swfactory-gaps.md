# What the design needs that swfactory does not provide

Checked against swfactory `cc5b536` (plugin 0.1.0). Only the merge time in G1 and G11 was re-checked against swfactory 0.7.0.

**Kind:** **(b)** swfactory records it, but Crewboard is not permitted to read it. **(c)** it is not recorded anywhere, or no way to do it exists.

**Plan:** **planned** means PLAN.md step 4 names it. It is not built, unless the row says **partly filled**. **Unplanned** means PLAN.md does not name it.

Nothing here is to be worked around.

## Files not permitted at first (b), now closed

| Id | Needed for | Decision |
| --- | --- | --- |
| G3 | Diff viewer, per-file line counts, code around a finding | Crewboard may read `round-<n>/diff.patch`. It still runs no git in a registered repo |
| G4 | Check command and output, results of earlier rounds | Crewboard may read `round-<n>/checks.json`. Show it escaped; never store or log it |

`result.json`, `run.json` and `approval.json` are not permitted. No feature needs them today.

## Missing data and actions (c)

| Id | Missing | Design that needs it | Features | Plan |
| --- | --- | --- | --- | --- |
| G1 | A record of a merge made by a person, of a stopped task or of an abandoned task. Auto-merge writes a `merged` state and a `merge` event. A merge made by hand is recorded in the same way, with the actor `person`, but only when swfactory's `sync.py` runs (by itself or when a build starts), and only if the merged head is the commit the gate decided on. The `time` of a `merge` event is still when swfactory recorded it, which for a hand merge is when it noticed the merge. Since swfactory 0.7.0 the event also has `merged_at`, which holds when GitHub says the pull request was merged. It is absent on earlier records and when GitHub gave no time. Until swfactory records the merge, the task stays `needs_human` or `would_merge`. There is no `stopped` state or event, and nothing records an abandoned task | Board Done column, "Merged", "Stopped by you", merged rows in Audit | F06, F08, F13, F15, F16 | **Partly filled** (auto-merge, and hand merges once noticed). Stop is planned (part 2) |
| G2 | A task before its spec is written | Open column "Queued", New task questions | F06, F21 | Creating a task is planned (part 2). A queued state is unplanned |
| G5 | Pending questions, their options and recommended answer. The spec writer asks in the session and writes nothing; the builder cannot ask | Inbox, "Question" cards, "Needs you" answer rows | F12, F20 | Answering is planned (part 2). A file that lists open questions is unplanned |
| G6 | Live agent activity: log lines, current file, last output time, idle or working per agent | Board agent strip, Task live activity, "Agent working" state | F06, F08 | Unplanned |
| G7 | The name of the person. Events say `person`. Crewboard's own actions are named from `git config user.name` | Audit "Who", person filter, "Held by" | F13, F17 | Unplanned |
| G8 | The installed swfactory version, and the control interface version. `version: 1` in the files is the file format only | Settings "installed: 0.1.0", version too old and too new states | F04 | Planned (part 2) |
| G9 | Files likely to change with the rule each would trigger; which verdicts will be required | Spec approval | F11 | File list planned (part 2). Rules and required verdicts are unplanned |
| G10 | The gate's conditions, each with pass or fail. Only free-text `reasons` exist, and reading them back into conditions would re-implement the gate | Merge review gate table | F24 | Unplanned |
| G11 | A `fixes: <task id>` spec field, reverts, the agreement answer, a time per stage | Metrics | F15, F16 | Planned (part 4). The merge time is recorded since 0.7.0, as `merged_at` on `merge` events (G1) |
| G12 | A way to change settings | Settings "Save settings" | F27 | Unplanned |
| G13 | An agent failing, or a rate limit | "Agent failed", "Rate limit reached" states | F26 | Planned (part 2). Whether a subagent failure can be seen is still to be checked |
| G14 | Whether a build is still running. A stopped script leaves the last state | Stop button, "Working · 3m 20s", "Quiet for 2m" | F07, F08, F23 | The task lock is planned (part 2) |
| G15 | A medium risk level. Risk is `low` or `high` | Board cards, style sheet | F06 | Unplanned |
| G16 | Who holds a task | "In use elsewhere" state, session refusals | F17 | Planned (part 2) |
| G17 | The model usage limit and reset time | Header "Limit 62% · resets 14:00" on every screen | none | Unplanned |
| G18 | A limit on tasks running at once, and minutes per stage | Settings "Limits" | F27 | Unplanned |
| G19 | "3 rounds are used up" as a recorded reason. `checks.py` reports it as an error and `gate.py` does not add it to `reasons`. A builder's UNSURE is now in `reasons` | Escalated card and panel, Inbox escalation | F12, F16, F26 | **Partly filled** (UNSURE). The rest is unplanned. The round count and verdicts can still be shown |
| G20 | Whether UX review is "not required" or "not run yet" | Task verdicts "not required: no UI files" | F09 | Unplanned. Task detail shows "no verdict saved" both when UX review is not required and when it has not run |
| G21 | Retry a step, view the full log, resume one task at a set time | "Agent failed" and "Rate limit" buttons | F26 | Unplanned |
| G22 | The options offered for an escalated task (new task, take over, abandon) | Inbox escalation | F20 | Unplanned |
| G23 | Whether a spec change after approval altered its content or only the status line. Both write `spec_written` with no result | Audit | F13 | Unplanned |
| G24 | Why auto-merge did not merge, or why opening the pull request failed. The event says `not merged` or `failed`; the reasons are printed in the session only | Board and Task detail, explaining why a task is still waiting | F12, F26 | Unplanned. A fixed reason code would avoid recording error text that can hold a token |

## Problems found while building with swfactory

P1 to P4 were seen while building F01 to F04, and P5 and P6 while building later features. These are faults or limits to fix in swfactory, not missing data.

| Id | Problem | Evidence | Effect |
| --- | --- | --- | --- |
| P1 | Older event logs hold many verdict events twice. Current swfactory logs a verdict once | `.factory/events.jsonl` had 11 exact duplicate lines (56 lines, 45 different), all `verdict` events, across F01, F02 and F03. Likely cause, not tested: `hooks.json` runs `save_verdict.py` both on `SubagentHandback` and on `SubagentStop` | Older logs still hold the pairs. Task detail (F08) and Audit (F13) show them once. Counts from events (F16) still have to allow for them |
| P2 | Opening the pull request for F03 failed once | `git push` was rejected with "cannot lock ref: reference already exists", although the branch was then on GitHub at the built commit. Running `publish.py` again worked. Cause unknown | The task showed `needs_human` with a `pull_request` event `failed` until the second run |
| P3 | No step looks at the built UI | For F03 the builder had no browser, and the UX reviewer read markup and styles only | Layout, themes and wrapping reach the pull request unchecked |
| P4 | The guard blocks commands that only mention a hook script | A Python heredoc that edited this document was refused with "agents may not run the factory's hooks", because its text named a hook script. `guard.py` matches the name anywhere in inline code | Harmless edits are refused |
| P5 | A saved diff can differ from what git wrote | Checked against swfactory plugin 0.2.1. `git()` in `scripts/common.py` reads git's output with `text=True`, and `checks.py` writes that to `round-<n>/diff.patch`. Text mode turns a lone carriage return into a newline | Crewboard's parser then usually refuses that diff as a whole, and Task detail shows the reason instead of the diff |
| P6 | The risk is read from `spec.md` in two ways | Checked against swfactory plugin 0.2.1. `low_risk()` in `common.py` looks only at the front matter and wants exactly one `risk: low` line. `status.py` takes, for `status.json`, the first line anywhere in the file that matches `risk: low` or `risk: high` | The two can disagree. The spec view then says that `status.json` records a different risk |

## Where the design differs from how swfactory works

These are not missing data. The design has to change, or swfactory does.

| Design | swfactory |
| --- | --- |
| A model per role; Builder shown as Standard | Models are set per tier (`strong`, `standard`). Each role's tier is fixed, and the builder runs as `strong` |
| "UI/UX: required when UI files changed" is a checkbox | It cannot be switched off |
| Approver verdict "changes" (Merge review sample) | The approver returns `pass` or `escalate` only |
| Role "Lead" | The nearest is the spec writer |
| "Approve spec and start building" is one button | Approve and build are separate commands (F18 is Release 2, F22 Release 3) |
| Settings shows editable commands and paths; first run says "Confirm its test command" | Only a person edits `factory.config.json`, by hand |
| "Stop. Both agents stop" | No stop exists yet |
| Send back from Merge review, to the Builder | PLAN.md lists send back without saying whether it covers a built change |
| Every escalated task can be handled in the UI | An escalated change is merged by hand on GitHub |

## features.md is partly out of date

Its last table says these are not in swfactory's plan: F11 files likely to change, F21 creating a task, F26 agent failure and rate limit. PLAN.md step 4 part 2 now includes all three. Only F27, changing settings, is still unplanned. That table in `features.md` has not been edited; only its F01 row now names the Sign in screen.

PLAN.md also says part 2 does not start until you have built a few features with swfactory and listed what was missing. This file can be that list.
