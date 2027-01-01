"""The "Review verdicts" and "Checks" panels of Task detail. The numbers are those of the F09 spec.

What happens only in the browser is checked by a person.
"""

import html
import json
import logging
import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import reader
from app.reader import Finding, Problem, Result, Results, Review, Round, Rounds
from app.store import Repo
from app.views import WHY
from app.views import board as read_board
from tests.test_access import new_client, sign_in
from tests.test_board import registered, save
from tests.test_reader import INVALID, NOT_COUNTS, NOT_TEXT, SURROGATE
from tests.test_repos import text
from tests.test_setup import EVENTS, MIB, STATUS, not_root, write
from tests.test_shell import CSS, OURS, ROOT
from tests.test_task import PAGE, TWO_ROUNDS, log, page

TASK = ".factory/001-a"
NAMES = ["security", "code", "ux", "approver"]
SHA = "0123456789abcdef"
OLD = "fedcba9876543210"
FINDING = {"severity": "blocking", "file": "a.py", "line": 3, "message": "Wrong"}
VERDICT: dict[str, Any] = {
    "reviewer": "code",
    "sha": SHA,
    "verdict": "changes",
    "summary": "One thing",
    "findings": [FINDING],
}
RESULT = {"name": "test", "command": "pytest -q", "exit_code": 0, "output": "1 passed"}
CHECKS: dict[str, Any] = {"sha": SHA, "passed": True, "results": [RESULT]}
REVIEW = Review(SHA, "changes", "One thing", [Finding("blocking", "a.py", 3, "Wrong")])
RESULTS = Results(SHA, [Result("test", "pytest -q", 0, "1 passed")])
NO_REVIEWS: dict[str, Any] = dict.fromkeys(NAMES, "missing")
NO_CHECKS = "No check results are saved for this task."
KINDS = {"pass": "ok", "fail": "bad", "changes": "bad", "escalate": "need",
         "no verdict saved": "idle", "cannot be read": "idle"}  # fmt: skip


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    repo = registered(client, tmp_path / "ledger-web")
    save(repo, commit=SHA)
    return repo


def path(number: int | str, name: str = "") -> str:
    return f"{TASK}/round-{number}" + (f"/{name}.json" if name else "")


def review(repo: Path, number: int, name: str = "code", **changes: Any) -> None:
    write(repo, path(number, name), json.dumps({**VERDICT, "reviewer": name, **changes}))


def checks(repo: Path, number: int, *results: dict[str, Any], **changes: Any) -> None:
    found = [{**RESULT, **result} for result in results or ({},)]
    write(repo, path(number, "checks"), json.dumps({**CHECKS, "results": found, **changes}))


def rounds(repo: Path) -> Rounds:
    found = reader.task_rounds(str(repo), "001-a")
    assert isinstance(found, Rounds)
    return found


def panel(client: TestClient, name: str) -> str:
    [found] = re.findall(rf'<section class="card rounds" aria-label="{name}">.*?</section>', page(client), re.DOTALL)
    return found


def plain(part: str) -> str:
    return text(f"</header>{part}")


def parts(client: TestClient, name: str = "Review verdicts") -> list[str]:
    """The text of each part of a panel, whose chips have the right shape."""
    found = panel(client, name)
    for kind, word in re.findall(r'class="chip (\w+)">([^<]+)<', found):
        assert KINDS[word] == kind
    return [plain(f"<div {part}") for part in re.split(r'<(?:div|p) (?=class="part)', found)[1:]]


# AC-1


def test_what_is_opened(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    review(repo, 1)
    checks(repo, 1)
    checks(repo, 2)
    for name in ("round-1/diff.patch", "round-2/diff.patch", "round-1/result.json", "worktree/round-2/code.json", "spec.md"):
        write(repo, f"{TASK}/{name}", "x")
    folders: dict[int, str] = {}
    opened, listed = set(), []
    real_open, real_list = os.open, os.listdir

    def record_open(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real_open(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        opened.add(folders[fd])
        assert flags & os.O_NOFOLLOW or path == "."
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        return fd

    def record_list(fd: int) -> list[str]:
        listed.append(folders[fd])
        return real_list(fd)

    monkeypatch.setattr(os, "open", record_open)
    monkeypatch.setattr(os, "listdir", record_list)
    reader.task_rounds(str(repo), "001-a")
    during = {name for name in opened if name.startswith(f"{repo}/")}
    opened.clear()
    lists = list(listed)
    reader.watch(str(repo))
    read_board([Repo(1, "x", str(repo))])
    monkeypatch.undo()
    # F10: only the newest diff.patch
    names = [".factory", TASK, path(1), path(1, "code"), path(1, "checks"), path(2),
             path(2, "checks"), f"{path(2)}/diff.patch"]  # fmt: skip
    assert during == {f"{repo}/{name}" for name in names}
    assert lists == [f"{repo}/{TASK}"]
    assert f"{repo}/{TASK}/spec.md" in opened and not any("round-" in name for name in opened)


def test_size_limits(repo: Path) -> None:
    for name, limit, content in (("code", MIB, VERDICT), ("checks", 10 * MIB, CHECKS)):
        write(repo, path(1, name), json.dumps(content).ljust(limit))
        write(repo, path(2, name), json.dumps(content).ljust(limit + 1))
    two, one = rounds(repo).rounds
    assert one == Round(1, {**NO_REVIEWS, "code": REVIEW}, RESULTS)
    problem = Problem(path(2, "code"), "too_large")
    assert two == Round(
        2, {**NO_REVIEWS, "code": problem}, Problem(path(2, "checks"), "too_large")
    )


def test_the_files_are_read_off_the_event_loop(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[int] = []

    async def loop() -> None:
        threads.append(threading.get_ident())

    client.app.app.add_api_route("/loop", loop)  # type: ignore[attr-defined]
    client.get("/loop")
    real = reader.rounds

    def recorded(factory: int, name: str) -> Any:
        threads.append(threading.get_ident())
        return real(factory, name)

    monkeypatch.setattr(reader, "rounds", recorded)
    page(client)
    client.get("/")
    assert len(threads) == 2 and threads[0] != threads[1]


# AC-2


def test_which_folders_are_rounds(repo: Path) -> None:
    for name in ("0", "01", "-1", "+1", "1.0", "x", "", "1 ", "1\n", "٣", "³"):
        review(repo, name)  # type: ignore[arg-type]
    write(repo, f"{TASK}/Round-4/code.json", json.dumps(VERDICT))
    write(repo, f"{TASK}/xround-4/code.json", json.dumps(VERDICT))
    assert rounds(repo) == Rounds([])
    for number in (9, 10, 2):
        review(repo, number)
    write(repo, f"{path(11)}/diff.patch", "x")
    (repo / path(12)).mkdir()
    assert [one.number for one in rounds(repo).rounds] == [10, 9, 2]


def test_only_the_ten_highest_are_opened(client: TestClient, repo: Path) -> None:
    for number in range(1, 11):
        checks(repo, number)
    assert "not read" not in page(client)
    review(repo, 11)
    (repo / path(12)).mkdir()  # opened, and then ignored
    found = rounds(repo)
    assert [one.number for one in found.rounds] == [11, 10, 9, 8, 7, 6, 5, 4, 3]
    assert found.skipped == 2
    for name in ("Review verdicts", "Checks"):
        assert "Older round folders that were not read: 2." in plain(panel(client, name))


def test_no_rounds(repo: Path) -> None:
    where = str(repo)
    assert reader.task_rounds(where, "001-a") == Rounds([])
    assert reader.task_rounds(where, "002-b") == Rounds([])
    assert reader.task_rounds(where, "../x") == Problem(None, "invalid_id")
    assert reader.task_rounds(f"{where}/none", "001-a") == Problem(".", "gone")


# AC-3, AC-4, AC-5


def refused(repo: Path, name: str, content: Any) -> Problem:
    write(repo, path(1, name), content if isinstance(content, str | bytes) else json.dumps(content))
    [one] = rounds(repo).rounds
    found = one.checks if name == "checks" else one.reviews[name]
    assert isinstance(found, Problem) and found.path == path(1, name)
    return found


def wrong(items: str, item: dict[str, Any], bad: dict[str, list[Any]]) -> list[tuple[str, Any]]:
    """Lists in which the second entry is wrong, or lacks a field."""
    values: list[Any] = [None, {}, "x", 1, [1], [None], [[]]]
    for field, each in bad.items():
        values += [[item, {**item, field: value}] for value in each]
        values.append([{name: item[name] for name in item if name != field}])
    return [(items, value) for value in values]


NO_TEXT = [None, 1.5, *NOT_TEXT]
BAD_VERDICTS = [
    *(("reviewer", value) for value in ["ux", "Code", "", *NO_TEXT]),
    *(("sha", value) for value in NO_TEXT),
    *(("verdict", value) for value in ["", "PASS", "s3cret", *NO_TEXT]),
    *(("summary", value) for value in NO_TEXT),
    *wrong("findings", FINDING, {
        "severity": ["", "high", *NO_TEXT], "file": NO_TEXT, "line": [None, *NOT_COUNTS],
        "message": NO_TEXT,
    }),
]  # fmt: skip
BAD_CHECKS = [
    *(("sha", value) for value in NO_TEXT),
    *(("passed", value) for value in [None, 0, 1, "true", [], {}]),
    *wrong("results", RESULT, {
        "name": NO_TEXT, "command": NO_TEXT, "exit_code": [None, True, 0.0, "0", []],
        "output": NO_TEXT,
    }),
]  # fmt: skip


@pytest.mark.parametrize(
    ("name", "record", "bad"), [("code", VERDICT, BAD_VERDICTS), ("checks", CHECKS, BAD_CHECKS)]
)
def test_unexpected_content(
    repo: Path, name: str, record: dict[str, Any], bad: list[tuple[str, Any]]
) -> None:
    for field, value in bad:
        found = refused(repo, name, {**record, field: value})
        assert found == Problem(path(1, name), "unexpected", field), value
    for field in record:
        without = {key: record[key] for key in record if key != field}
        assert refused(repo, name, without).field == field


@pytest.mark.parametrize("name", ["code", "checks"])
def test_invalid_files(repo: Path, name: str) -> None:
    for content in INVALID:
        assert refused(repo, name, content).reason == "invalid"
    assert refused(repo, name, "").reason == "empty"


def test_accepted_values(repo: Path) -> None:
    extra = {"extra": [SURROGATE], "version": "x"}
    review(repo, 1, findings=[{**FINDING, **extra}], criteria=5, **extra)
    checks(repo, 1, extra, base=None, **extra)
    assert rounds(repo).rounds == [Round(1, {**NO_REVIEWS, "code": REVIEW}, RESULTS)]
    line = {**FINDING, "severity": "advisory", "file": "", "line": 0, "message": ""}
    review(repo, 1, sha="", verdict="escalate", summary="", findings=[line])
    checks(repo, 1, {"name": "", "command": "", "exit_code": -9, "output": ""}, sha="", passed=False)
    [one] = rounds(repo).rounds
    assert one.reviews["code"] == Review("", "escalate", "", [Finding("advisory", "", 0, "")])
    assert one.checks == Results("", [Result("", "", -9, "")])


@pytest.mark.parametrize("name", ["code", "checks"])
@pytest.mark.parametrize("kind", ["link", "broken", "folder", "fifo"])
def test_only_regular_files_are_read(
    client: TestClient, repo: Path, tmp_path: Path, name: str, kind: str
) -> None:
    file = repo / path(1, name)
    file.parent.mkdir()
    if kind == "folder":
        file.mkdir()
    elif kind == "fifo":
        os.mkfifo(file)
    else:
        content = VERDICT if name == "code" else CHECKS
        real = write(tmp_path, "real.json", json.dumps(content))
        file.symlink_to(real if kind == "link" else tmp_path / "nothing")
    review(repo, 1, "ux")
    [one] = rounds(repo).rounds
    reason = "link" if kind in ("link", "broken") else "not_file"
    problem = Problem(path(1, name), reason)  # type: ignore[arg-type]
    assert (one.checks if name == "checks" else one.reviews["code"]) == problem
    shown = plain(page(client))
    assert f"{path(1, name)} {WHY[reason]}" in shown  # type: ignore[index]
    assert "One thing" in shown and "Activity" in shown


@pytest.mark.parametrize(
    ("kind", "reason"),
    [("link", "link"), ("broken", "link"), ("file", "not_folder"), ("fifo", "not_folder")],
)
def test_round_folders_of_another_kind(
    client: TestClient, repo: Path, tmp_path: Path, kind: str, reason: Any
) -> None:
    review(repo, 1)
    folder = repo / path(2)
    if kind == "file":
        folder.write_text("x")
    elif kind == "fifo":
        os.mkfifo(folder)
    else:
        write(tmp_path, "real/code.json", json.dumps(VERDICT))
        folder.symlink_to(tmp_path / ("real" if kind == "link" else "nothing"))
    problem = Problem(path(2), reason)
    assert rounds(repo).rounds[0] == Round(2, dict.fromkeys(NAMES, problem), problem, problem)
    why = f"{path(2)} {WHY[problem.reason]}"
    assert parts(client) == [*(f"{name} cannot be read {why}" for name in NAMES), "Round 1: 1 finding"]
    assert parts(client, "Checks")[0].startswith(f"Round 2 {why}")
    # As an earlier round, it gives the problem once.
    checks(repo, 3)
    assert parts(client)[4:] == [
        f"Round 2: 0 findings, not counting what cannot be read {why}", "Round 1: 1 finding",
    ]  # fmt: skip


@not_root
@pytest.mark.parametrize("mode", [0, 0o400])
def test_a_round_folder_without_permission(repo: Path, mode: int) -> None:
    review(repo, 1)
    (repo / path(1)).chmod(mode)
    try:
        [one] = rounds(repo).rounds
    finally:
        (repo / path(1)).chmod(0o700)
    assert one.checks == one.reviews["ux"] == Problem(path(1), "unreadable")


@not_root
def test_a_file_without_permission(repo: Path) -> None:
    review(repo, 1)
    (repo / path(1, "code")).chmod(0)
    assert rounds(repo).rounds[0].reviews["code"] == Problem(path(1, "code"), "unreadable")


@not_root
def test_a_task_folder_that_cannot_be_listed(client: TestClient, repo: Path) -> None:
    review(repo, 1)
    checks(repo, 1)
    (repo / TASK).chmod(0o100)
    try:
        found = reader.task_rounds(str(repo), "001-a")
        verdicts, results = parts(client), parts(client, "Checks")
    finally:
        (repo / TASK).chmod(0o700)
    assert found == Problem(TASK, "unreadable")
    why = f"{TASK} {WHY['unreadable']}"
    assert verdicts == [why, *(f"{name} cannot be read" for name in NAMES)]
    assert len(results) == 1 and results[0].startswith(why) and NO_CHECKS not in results[0]


# AC-6, AC-7, AC-8, AC-9


def test_no_verdicts(client: TestClient, repo: Path) -> None:
    assert '<h2 class="ph">Review verdicts</h2>' in page(client)
    assert parts(client) == [f"{name} no verdict saved" for name in NAMES]
    checks(repo, 3)
    found = page(client)
    assert '<h2 class="ph">Review verdicts · round 3</h2>' in found
    assert "not required" not in found and "not run" not in found
    assert re.findall("<h2[^>]*>([^<]*)", found) == ["Activity", "Review verdicts · round 3", "Diff", "Checks"]


def test_the_newest_verdict_of_each_reviewer(client: TestClient, repo: Path) -> None:
    review(repo, 1, "security", sha=OLD, verdict="pass", summary="Old", findings=[])
    review(repo, 1, "code", sha=OLD, summary="s3cret")
    review(repo, 2, "code", summary="New", findings=[])
    review(repo, 2, "approver", verdict="escalate", summary="Ask", findings=[])
    assert parts(client) == [
        "security pass From round 1, commit fedcba9 Old",
        "code changes New",
        "ux no verdict saved",
        "approver escalate Ask",
        "Round 1: 1 finding",
    ]


@pytest.mark.parametrize("commit", [None, "", SHA[:7]])
def test_no_current_commit(client: TestClient, repo: Path, commit: str | None) -> None:
    save(repo, commit=commit)
    review(repo, 1, sha=commit or "")
    checks(repo, 1, sha=commit or "")
    found = plain(page(client))
    assert ("From round 1, commit" in found) == (not commit)
    assert ("current commit" in found) == bool(commit)
    review(repo, 1)
    checks(repo, 1)
    found = plain(page(client))
    assert "From round 1, commit 0123456" in found and "current commit" not in found


# AC-10


def test_a_refused_verdict_is_not_replaced(client: TestClient, repo: Path) -> None:
    review(repo, 1, summary="Older")
    review(repo, 2, summary="s3cret", verdict="s3cret")
    found = parts(client)
    assert found[1] == f"code cannot be read {path(2, 'code')} {WHY['unexpected']} Field: verdict"
    assert "Older" not in "".join(found) and "s3cret" not in page(client)


# AC-11, AC-12


def test_summaries_and_findings(client: TestClient, repo: Path) -> None:
    findings = [
        {**FINDING, "file": "b.py", "line": 14},
        {**FINDING, "severity": "advisory", "line": 0, "message": "Maybe"},
        FINDING,
    ]
    review(repo, 1, summary="First\n\nsecond", findings=findings)
    found = panel(client, "Review verdicts")
    assert '<p class="summary">First\n\nsecond</p>' in found
    assert OURS[".summary"]["white-space"] == "pre-wrap"
    assert [plain(item) for item in re.findall("<li>.*?</li>", found, re.DOTALL)] == [
        "b.py:14 · blocking Wrong", "a.py · not blocking Maybe", "a.py:3 · blocking Wrong",
    ]  # fmt: skip
    assert not re.search("<(a|button)[ >]", found)


# AC-13


def test_earlier_rounds(client: TestClient, repo: Path) -> None:
    review(repo, 1, findings=[FINDING, FINDING])
    review(repo, 1, "approver", summary="s3cret", findings=[{**FINDING, "severity": "advisory"}])
    checks(repo, 2)
    review(repo, 3, "ux", findings=[FINDING])
    write(repo, path(3, "security"), "")
    review(repo, 4, "ux", findings=[])
    review(repo, 10)
    review(repo, 10, "approver")
    found = parts(client)
    assert found[4:] == [
        "Round 4: 0 findings",
        f"Round 3: 1 finding, not counting what cannot be read {path(3, 'security')} {WHY['empty']}",
        "Round 2: no verdict saved",
        "Round 1: 3 findings",
    ]
    assert "s3cret" not in page(client) and "fixed" not in " ".join(found).lower()


# AC-14, AC-15


def test_check_results(client: TestClient, repo: Path) -> None:
    checks(repo, 2, sha=OLD)
    write(repo, path(9, "checks"), "[]")
    checks(repo, 10, {"name": "lint", "exit_code": 2, "command": "ruff ."}, {"exit_code": -1}, {})
    review(repo, 11)
    end = "swfactory keeps only the end of a long output."
    latest = (
        "Round 10 · 0123456 · current commit "
        "lint fail exit code 2 ruff . Output of lint, round 10 1 passed "
        "test fail exit code -1 pytest -q Output of test, round 10 1 passed "
        "test pass exit code 0 pytest -q Output of test, round 10 1 passed"
    )
    oldest = "Round 2 · fedcba9 test pass exit code 0 pytest -q Output of test, round 2 1 passed"
    assert parts(client, "Checks") == [
        latest,
        f"Round 9 {path(9, 'checks')} {WHY['invalid']}",
        f"{oldest} {end}",
    ]


def test_no_check_results(client: TestClient, repo: Path) -> None:
    review(repo, 1)
    assert NO_CHECKS in panel(client, "Checks")
    write(repo, path(1, "checks"), "")
    assert NO_CHECKS not in panel(client, "Checks")


# AC-16, AC-17, AC-21


def test_outputs(client: TestClient, repo: Path) -> None:
    checks(repo, 2, {"exit_code": 1, "output": "\n  a\n<b>"}, {"output": ""}, {"output": "\x1b[0m"}, {})
    checks(repo, 1)
    found = panel(client, "Checks")
    assert re.findall("<details[^>]*>", found) == [
        f'<details id="output-{which}">' for which in ("2-1", "2-4", "1-1")
    ]
    # HTML drops the first newline in a pre.
    assert (
        '<summary id="output-2-1-label">Output<span class="unseen"> of test, round 2</span></summary>'
        '<pre class="mono">\n\n  a\n&lt;b&gt;</pre></details>'
    ) in found
    assert found.count("No output.") == 2
    ids = re.findall(r'\sid="([^"]+)"', client.get(PAGE).text)
    assert len(ids) == len(set(ids))


def test_color_codes_are_removed(client: TestClient, repo: Path) -> None:
    output = "\x1b[1;31mred\x1b[0m \x1b[38;2;1;2;3mx\x1b[m\x1b[K [31m [ok] \x1b[" + "1" * 20
    checks(repo, 1, {"output": output})
    assert '<pre class="mono">\nred x [31m [ok] \x1b[' in panel(client, "Checks")
    for part in ("\x1b[" * 1_000_000, "\x1b[" + "1" * 5_000_000):  # soon enough
        checks(repo, 1, {"output": part})
        assert part in client.get(PAGE).text


# AC-18


def test_output_is_not_kept(
    client: TestClient, repo: Path, data_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    checks(repo, 2, {"output": "s3cret"})
    checks(repo, 1, {"output": "s3cret", "exit_code": "s3cret"})
    write(repo, path(1, "code"), '{"s3cret": s3cret')
    response = client.get(PAGE)
    assert response.text.count("s3cret") == 1
    assert response.headers["cache-control"] == "no-store"
    assert "s3cret" not in caplog.text
    files = [file for file in data_folder.rglob("*") if file.is_file()]
    assert files and not any(b"s3cret" in file.read_bytes() for file in files)


# AC-19, AC-20


def test_text_is_escaped(client: TestClient, repo: Path) -> None:
    bad = "<img src=x onerror=alert(1)>\"&'</pre>"
    review(repo, 1, sha=bad, summary=bad, findings=[{**FINDING, "file": bad, "message": bad}])
    checks(repo, 1, {"name": bad, "command": bad, "output": bad}, sha=bad)
    found = client.get(PAGE).text
    # The summary, two in the finding, the check's name twice, its command and its output
    assert "<img" not in found and found.count(str(html.escape("<img src=x"))) == 7
    assert not re.search(r"<style|\sstyle=|<script(?! src=)|https?://", found)
    assert found.count("</pre>") == 1


def test_the_panels_do_not_need_the_event_log(client: TestClient, repo: Path) -> None:
    review(repo, 1)
    checks(repo, 1)
    log(repo, *TWO_ROUNDS)
    order = [page(client).index(f'aria-label="{name}"') for name in ("Activity", "Review verdicts", "Checks")]
    assert order == sorted(order)
    (repo / EVENTS).unlink()
    (repo / EVENTS).mkdir()
    found = page(client)
    assert "Stages and activity cannot be shown." in found
    area = found.split('<div id="task">')[1].split("</main>")[0]
    assert "One thing" in area and "1 passed" in area


# AC-22, AC-23, AC-24: how the script and the style sheet are written. A person checks the effect.


def test_opened_outputs_are_kept() -> None:
    script = (ROOT / "app/static/live.js").read_text()
    assert 'querySelectorAll("details[open]")' in script and '"htmx:afterSwap"' in script


def test_long_text_wraps() -> None:
    assert OURS[".rounds"]["overflow-wrap"] == "anywhere"
    assert OURS[".check pre"]["white-space"] == "pre-wrap"
    added = CSS.split(".rounds{")[1]
    assert "overflow:" not in added and "height:" not in added.replace("line-height:", "").replace(
        "min-height:", ""
    )


def test_reading_changes_nothing_and_closes_files(repo: Path) -> None:
    def snapshot() -> list[tuple[Path, int]]:
        return [(file, file.lstat().st_mtime_ns) for file in sorted(repo.rglob("*"))]

    review(repo, 1)
    write(repo, path(2, "code"), "{")
    write(repo, path(3), "x")
    (repo / path(4)).mkdir()
    before, files = snapshot(), len(os.listdir("/dev/fd"))
    rounds(repo)
    reader.task_rounds(f"{repo}/{STATUS}", "001-a")
    assert len(os.listdir("/dev/fd")) == files and snapshot() == before
