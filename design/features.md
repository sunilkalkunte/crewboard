# Crewboard features

Build in this order. One `/swfactory:new` per feature. Split a feature if it would pass 400 lines of production code.

## Release 1: watch and audit
| # | Feature | Screen |
| --- | --- | --- |
| F01 | App skeleton, localhost only, local login token, protection against cross-site requests | Sign in, All |
| F02 | Layout, navigation, light and dark themes, colors and components | Style sheet |
| F03 | Register and remove repos, with a first-run state | Projects |
| F04 | Check swfactory setup and version for each repo | Projects |
| F05 | Read status files and event log safely, including missing or broken files | None |
| F06 | Board with four columns, card details and empty state | Board |
| F07 | Live updates, last updated time and lost connection state | All |
| F08 | Task detail: stage timeline and agent activity | Task detail |
| F09 | Review verdicts, findings by file and line, check results | Task detail |
| F10 | Diff viewer | Task detail |
| F11 | Spec view: acceptance criteria and risk level | Spec approval |
| F12 | "Needs you" list | Board, Inbox |
| F13 | Audit timeline with filters and links from a task | Audit |
| F14 | CSV export | Audit |
| F15 | Metrics: lead time and first-round pass rate | Metrics |
| F16 | Metrics: escalation rate, escaped defects and gate agreement | Metrics |

## Release 2: approve
| # | Feature | Screen |
| --- | --- | --- |
| F17 | Shared action handling: pending, refused with reason, another session holds the task | All |
| F18 | Approve a spec | Spec approval |
| F19 | Send back a spec with a reason | Spec approval |
| F20 | Answer a question: recommended answer, other options, free text | Inbox |

## Release 3: run
| # | Feature | Screen |
| --- | --- | --- |
| F21 | New task from a goal, with repo picker and questions | New task |
| F22 | Start a build | Task detail |
| F23 | Stop a build, with confirmation | Task detail |
| F24 | Merge review: criteria, verdicts, tests, changed lines, escalation reasons | Merge review |
| F25 | Merge when the gate allows, with confirmation and the agreement question | Merge review |
| F26 | Failure states: agent failed, rate limit, checks failing, escalated | Board, Task detail |
| F27 | Settings: commands, models, reviewers, protected paths, limits | Projects |

## Before release
| # | Feature | Screen |
| --- | --- | --- |
| F28 | Keyboard use, contrast and status never shown by color alone | All |
| F29 | Install steps, README and licence | None |

## Needs swfactory support that is not yet in its plan
| Feature | Missing |
| --- | --- |
| F11 | The spec has no list of files likely to change |
| F21 | The control interface does not list creating a task |
| F26 | No record of an agent failing or a rate limit |
| F27 | No way to change settings; show them read-only until there is |
