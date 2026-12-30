# What the design needs that swfactory does not provide

Checked against swfactory `1f04641` (plugin 0.1.0).

**Kind:** **(b)** swfactory records it, but Crewboard is not permitted to read it. **(c)** it is not recorded anywhere, or no way to do it exists.

**Plan:** **planned** means PLAN.md step 4 names it. It is not built. **Unplanned** means PLAN.md does not name it.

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
| G1 | Any record of a merge, a stopped task or an abandoned task. No `merged` or `stopped` state or event | Board Done column, "Merged", "Stopped by you", merged rows in Audit | F06, F08, F13, F15, F16 | Partly planned: merge time in part 4, merge in part 3, stop in part 2. Hand merges are planned for metrics only |
| G2 | A task before its spec is written | Open column "Queued", New task questions | F06, F21 | Creating a task is planned (part 2). A queued state is unplanned |
| G5 | Pending questions, their options and recommended answer. The spec writer asks in the session and writes nothing; the builder cannot ask | Inbox, "Question" cards, "Needs you" answer rows | F12, F20 | Answering is planned (part 2). A file that lists open questions is unplanned |
| G6 | Live agent activity: log lines, current file, last output time, idle or working per agent | Board agent strip, Task live activity, "Agent working" state | F06, F08 | Unplanned |
| G7 | The name of the person. Events say `person`. Crewboard's own actions are named from `git config user.name` | Audit "Who", person filter, "Held by" | F13, F17 | Unplanned |
| G8 | The installed swfactory version, and the control interface version. `version: 1` in the files is the file format only | Settings "installed: 0.1.0", version too old and too new states | F04 | Planned (part 2) |
| G9 | Files likely to change with the rule each would trigger; which verdicts will be required | Spec approval | F11 | File list planned (part 2). Rules and required verdicts are unplanned |
| G10 | The gate's conditions, each with pass or fail. Only free-text `reasons` exist, and reading them back into conditions would re-implement the gate | Merge review gate table | F24 | Unplanned |
| G11 | A `fixes: <task id>` spec field, reverts, the merge time, the agreement answer, a time per stage | Metrics | F15, F16 | Planned (part 4) |
| G12 | A way to change settings | Settings "Save settings" | F27 | Unplanned |
| G13 | An agent failing, or a rate limit | "Agent failed", "Rate limit reached" states | F26 | Planned (part 2). Whether a subagent failure can be seen is still to be checked |
| G14 | Whether a build is still running. A stopped script leaves the last state | Stop button, "Working · 3m 20s", "Quiet for 2m" | F07, F08, F23 | The task lock is planned (part 2) |
| G15 | A medium risk level. Risk is `low` or `high` | Board cards, style sheet | F06 | Unplanned |
| G16 | Who holds a task | "In use elsewhere" state, session refusals | F17 | Planned (part 2) |
| G17 | The model usage limit and reset time | Header "Limit 62% · resets 14:00" on every screen | none | Unplanned |
| G18 | A limit on tasks running at once, and minutes per stage | Settings "Limits" | F27 | Unplanned |
| G19 | "3 rounds are used up" as a recorded reason. `checks.py` reports it as an error and `gate.py` does not add it to `reasons`. A builder's UNSURE is not recorded either | Escalated card and panel, Inbox escalation | F12, F16, F26 | Unplanned. The round count and verdicts can still be shown |
| G20 | Whether UX review is "not required" or "not run yet" | Task verdicts "not required: no UI files" | F09 | Unplanned |
| G21 | Retry a step, view the full log, resume one task at a set time | "Agent failed" and "Rate limit" buttons | F26 | Unplanned |
| G22 | The options offered for an escalated task (new task, take over, abandon) | Inbox escalation | F20 | Unplanned |
| G23 | Whether a spec change after approval altered its content or only the status line. Both write `spec_written` with no result | Audit | F13 | Unplanned |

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
