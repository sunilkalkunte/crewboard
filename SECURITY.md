# Security

## Reporting a problem

Use **Report a vulnerability** on this repository's Security tab. Do not describe the problem in a
public issue or pull request.

Only if you cannot use GitHub's private reporting, email security@sunilkalkunte.in.

There are no releases yet, so fixes go to `main` only.

A problem in swfactory's agents, hooks or merge gate belongs to
[swfactory](https://github.com/sunilkalkunte/swfactory/blob/main/SECURITY.md).

## What Crewboard is built for

One person on their own machine. It listens on 127.0.0.1 only, over plain HTTP, and asks for a token
printed in the terminal. Do not expose it to a network, for example through a proxy or a tunnel.

It treats everything read from a repository as untrusted.

## Known limits

These are known and not fixed. You do not need to report them again.

- **Shared cookie.** Browsers do not separate cookies by port, so another web server on the same host
  name receives the session cookie and can use it until you sign out or Crewboard restarts.
- **Unresponsive folders.** A repository on a network mount that stops answering can stall Crewboard:
  adding it can block every page, and repeated retries from the Board can use up the server's threads.
- **Very large event logs.** A repository with a very large `.factory/events.jsonl` can make pages
  slow, most of all Projects, which reads every line. Files over 10 MiB are not read.
- **Very large diffs.** A `diff.patch` near 10 MiB with many files can make Task detail slow. Only a
  single file (1,500 lines) and the whole patch (10 MiB) are limited, not the total lines shown.
- **Exported audit history.** The file from "Export CSV" holds people's names and repository paths,
  so take care where you keep and send it. It does not show whether anything could not be read; the
  Audit page does.
- **Formulas in an export.** Values that a spreadsheet could run as a formula are neutralised for
  reading the file as comma-separated. A spreadsheet set to split on another character, such as a
  semicolon, may still treat part of a value as a formula.
- **Shared data folder.** If `CREWBOARD_DATA_DIR` names a folder that other users can write to, they
  can redirect or read the database. The default, `~/.crewboard`, is private when Crewboard creates
  it.
