"""The "Diff" panel of Task detail and the parser behind it. The numbers are those of the F10 spec.

What happens only in the browser is checked by a person.
"""

import html
import logging
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import reader
from app.reader import Broken, File, Line, Problem
from app.views import WHY
from tests.test_access import new_client, sign_in
from tests.test_board import registered, save
from tests.test_setup import EVENTS, MIB, not_root, write
from tests.test_shell import OURS, ROOT
from tests.test_task import PAGE, page
from tests.test_verdicts import (
    CHECKS,
    FINDING,
    NAMES,
    OLD,
    SHA,
    TASK,
    checks,
    path,
    plain,
    review,
)

NONE = "No diff is saved for this task."
SCRIPT = (ROOT / "app/static/live.js").read_text()
CHANGE = """diff --git a/a.py b/a.py
index 1111111..2222222 100644
--- a/a.py
+++ b/a.py
@@ -1,3 +1,4 @@ def f():
 one
-two
+2
+  <b>
 four
@@ -20 +21 @@
-x
\\ No newline at end of file
+y
"""
LINES = [
    Line("@", "@@ -1,3 +1,4 @@ def f():"),
    Line(" ", "one", 1, 1),
    Line("-", "two", 2, None),
    Line("+", "2", None, 2),
    Line("+", "  <b>", None, 3),
    Line(" ", "four", 3, 4),
    Line("@", "@@ -20 +21 @@"),
    Line("-", "x", 20, None),
    Line("\\", "\\ No newline at end of file"),
    Line("+", "y", None, 21),
]
DELETED = """diff --git a/gone.py b/gone.py
deleted file mode 100644
index 1111111..0000000
--- a/gone.py
+++ /dev/null
@@ -1 +0,0 @@
-x
"""
LINKED = """diff --git a/gone.py b/gone.py
new file mode 120000
index 0000000..1111111
--- /dev/null
+++ b/gone.py
@@ -0,0 +1 @@
+target
\\ No newline at end of file
"""
BINARY = """diff --git a/p.png b/p.png
index 1111111..2222222 100644
Binary files a/p.png and b/p.png differ
"""
MODE = """diff --git a/run b/run
old mode 100644
new mode 100755
"""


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


def patch(repo: Path, content: str | bytes, number: int = 1, sha: str | None = SHA) -> None:
    write(repo, f"{path(number)}/diff.patch", content)
    if sha is not None:
        checks(repo, number, sha=sha)


def added(name: str, count: int) -> str:
    """A change that leaves `count` diff lines: one of context, and otherwise added."""
    lines = " x\n" + "+x\n" * (count - 1)
    return (
        f"diff --git a/{name} b/{name}\nindex 1111111..2222222 100644\n--- a/{name}\n+++ b/{name}\n"
        f"@@ -1 +1,{count} @@\n{lines}"
    )


def panel(client: TestClient, name: str = "Diff") -> str:
    [found] = re.findall(rf'<section class="card rounds" aria-label="{name}".*?</section>', page(client), re.DOTALL)
    return found


def heading(client: TestClient) -> str:
    [found] = re.findall('<h2 class="ph">(.*?)</h2>', panel(client))
    return found


def files(client: TestClient) -> dict[str, str]:
    """The content of each file by the text of its button, after checking how they belong together."""
    found = panel(client)
    shown = re.split('<div class="file" ', found)
    buttons = re.findall(r'<button type="button" class="btn mono" ([^>]*)>([^<]*)</button>', shown[0])
    assert len(buttons) == len(shown) - 1 == found.count("<button")
    contents = []
    for number, (attributes, _) in enumerate(buttons):
        match = re.fullmatch(
            r'id="file-([0-9a-f-]+)" aria-controls="diff-([0-9a-f-]+)" aria-pressed="(true|false)"', attributes
        )
        assert match and match[1] == match[2] and match[3] == ("false" if number else "true")
        start = f'id="diff-{match[1]}"{" hidden" if number else ""}>'
        assert shown[number + 1].startswith(start)
        contents.append(shown[number + 1].removeprefix(start))
    return {html.unescape(name): content for (_, name), content in zip(buttons, contents, strict=True)}


def rows(part: str) -> list[Any]:
    """Diff lines as (class, old, new, sign, text). Other lines and notes as their text."""
    part = part.split('<div class="lines"')[1]
    found: list[Any] = []
    for line, note in re.findall(r'<div class="mono(.*?)</div>|<p class="note">(.*?)</p>', part, re.DOTALL):
        cells = re.findall("<span>(.*?)</span>", line, re.DOTALL)
        if cells:
            found.append((line.split('"')[0].strip(), *map(html.unescape, cells)))
        else:
            found.append(plain(f"<p>{note}</p>") if note else html.unescape(line.split(">", 1)[1]))
    return found


def notes(part: str) -> list[str]:
    above = part.split('<div class="lines"')[0]
    return [plain(f"<p>{one}</p>") for one in re.findall('<p class="note">(.*?)</p>', above)]


def diffs(repo: Path) -> dict[int, Any]:
    found = reader.task_rounds(str(repo), "001-a")
    assert isinstance(found, reader.Rounds)
    return {one.number: one.diff for one in found.rounds if one.diff != "missing"}


# AC-1


def test_the_newest_diff_is_shown(client: TestClient, repo: Path) -> None:
    patch(repo, CHANGE, 1)
    patch(repo, DELETED, 2, OLD)
    checks(repo, 3)
    write(repo, f"{path(4)}/diff.patch", BINARY)  # ignored, because the round has no other file
    assert list(diffs(repo)) == [2]
    assert list(files(client)) == ["gone.py (deleted)"]
    assert heading(client) == "Diff · round 2, commit fedcba9"


def test_diffs_of_rounds_that_are_not_read(client: TestClient, repo: Path) -> None:
    patch(repo, CHANGE, 1)
    for number in range(2, 12):
        checks(repo, number)
    shown = plain(panel(client))
    assert NONE in shown and "Older round folders that were not read: 1." in shown


# AC-2. What is opened, and in which thread, is also tested in test_verdicts.py.


def test_the_size_limit(client: TestClient, repo: Path) -> None:
    start = added("a.py", 2).removesuffix("x\n")
    patch(repo, start.ljust(10 * MIB - 1, "x") + "\n")
    assert diffs(repo)[1][0].added == 1
    patch(repo, start.ljust(10 * MIB, "x") + "\n")
    assert diffs(repo) == {1: Problem(f"{path(1)}/diff.patch", "too_large")}
    assert f"{path(1)}/diff.patch This file is too large." in plain(panel(client))


# AC-3


@pytest.mark.parametrize("kind", ["link", "broken", "folder", "fifo"])
def test_a_refused_file(client: TestClient, repo: Path, tmp_path: Path, kind: str) -> None:
    patch(repo, CHANGE, 1)
    checks(repo, 2)
    review(repo, 2)
    file = repo / path(2) / "diff.patch"
    if kind == "folder":
        file.mkdir()
    elif kind == "fifo":
        os.mkfifo(file)
    else:
        file.symlink_to(write(tmp_path, "real", CHANGE) if kind == "link" else tmp_path / "nothing")
    why = WHY["link" if kind in ("link", "broken") else "not_file"]
    heading = "Diff · round 2, commit 0123456"
    assert plain(panel(client)) == f"{heading} {path(2)}/diff.patch {why}"
    assert "One thing" in page(client) and 'href="#' not in page(client)


def test_a_refused_round_folder(client: TestClient, repo: Path, tmp_path: Path) -> None:
    patch(repo, CHANGE, 1)
    write(tmp_path, "real/diff.patch", CHANGE)
    (repo / path(2)).symlink_to(tmp_path / "real")
    assert plain(panel(client)) == f"Diff · round 2, commit unknown {path(2)} {WHY['link']}"


@not_root
def test_a_file_without_permission(repo: Path) -> None:
    patch(repo, CHANGE)
    (repo / path(1) / "diff.patch").chmod(0)
    assert diffs(repo) == {1: Problem(f"{path(1)}/diff.patch", "unreadable")}


# AC-4


def changed(before: str, after: str, text: str = CHANGE) -> str:
    assert text.count(before) == 1
    return text.replace(before, after)


BAD = [
    "x", "\n", "s3cret\n" + CHANGE, CHANGE + "s3cret\n", CHANGE + "\n", CHANGE.removesuffix("\n"),
    CHANGE.removesuffix("+y\n"), CHANGE + "+z\n", CHANGE.split("@@")[0], CHANGE.split("---")[0],
    CHANGE.split("index")[0], CHANGE.replace("\n", "\r\n"),
    changed("-1,3", "-1,2"), changed("-1,3", "-1,4"), changed("+1,4", "+1,3"),
    changed("-20 ", "-2 "), changed("+21 ", "+4 "), changed("-1,3", "-0,3"),
    changed("-1,3", "-1,"), changed("-1,3", "-1," + "9" * 5000), changed("-1,3", "-١,3"),
    changed("@@ -20", "@@@ -20"), changed("@@ -20 +21 @@", "@@ -20,0 +21,0 @@"),
    changed(" four", "four"), changed("No newline", "No new line"),
    changed("-x\n\\ No newline at end of file\n", "\\ No newline at end of file\n-x\n"),
    changed("--- a/a.py", "--- a/b.py"), changed("+++ b/a.py", "+++ b/b.py"),
    changed("+++ b/a.py", "+++ /dev/null"), changed("diff --git a/a.py", "diff --git a/b.py"),
    changed("index", "s3cret\nindex"), changed("diff --git", "diff --cc"),
    CHANGE.replace("a/a.py", "a.py").replace("b/a.py", "a.py"), CHANGE.replace("a.py", ""),
    CHANGE.replace("a/a.py", '"a/\\9"').replace("b/a.py", '"b/\\9"'),
    changed("--- /dev/null", "--- a/gone.py", LINKED),
    changed("b/p.png differ", "b/q.png differ", BINARY), BINARY + "@@ -1 +1 @@\n-a\n+b\n",
    MODE + "@@ -1 +1 @@\n-a\n+b\n", MODE.split("new")[0],
    "diff --git a/a b/b\nsimilarity index 90%\nrename from a\nrename to b\n",
    "diff --git a/a b/b\nsimilarity index 100%\nrename from a\nrename to c\n",
    "diff --git a/a b/b\nsimilarity index 100%\nrename from a\n",
]  # fmt: skip


@pytest.mark.parametrize("content", BAD)
def test_a_patch_that_is_not_a_diff(client: TestClient, repo: Path, content: str) -> None:
    patch(repo, DELETED + content)
    assert diffs(repo) == {1: Problem(f"{path(1)}/diff.patch", "not_diff")}


def test_nothing_of_a_bad_patch_is_shown(client: TestClient, repo: Path) -> None:
    patch(repo, CHANGE + "s3cret\n")
    why = "Crewboard cannot read this file as a Git diff."
    assert plain(panel(client)) == f"Diff · round 1, commit 0123456 {path(1)}/diff.patch {why}"


# AC-5, AC-11


def test_no_diff(client: TestClient, repo: Path) -> None:
    assert plain(panel(client)) == f"Diff {NONE}"
    checks(repo, 1)
    assert plain(panel(client)) == f"Diff {NONE}"
    patch(repo, "")
    assert plain(panel(client)) == "Diff · round 1, commit 0123456 This diff changes no files."


@not_root
def test_a_task_folder_that_cannot_be_listed(client: TestClient, repo: Path) -> None:
    patch(repo, CHANGE)
    (repo / TASK).chmod(0o100)
    try:
        assert plain(panel(client)) == f"Diff {TASK} {WHY['unreadable']}"
    finally:
        (repo / TASK).chmod(0o700)


@pytest.mark.parametrize("content", [None, "{", '{"sha": ""}', "empty"])
def test_an_unknown_commit(client: TestClient, repo: Path, content: str | None) -> None:
    review(repo, 1, sha="" if content == "empty" else SHA)
    patch(repo, CHANGE, sha="" if content == "empty" else None)
    if content and content != "empty":
        write(repo, path(1, "checks"), content)
    assert heading(client) == "Diff · round 1, commit unknown"
    [(name, part)] = files(client).items()
    assert name == "a.py" and len(rows(part)) == len(LINES)
    assert "Wrong" not in part and 'href="#' not in page(client)


# AC-6, AC-7


def git(folder: Path, *args: str) -> bytes:
    settings = ["user.name=x", "user.email=x@example.com", "commit.gpgsign=false", "core.hooksPath=/dev/null"]
    command = ["git", "-C", str(folder), *(part for one in settings for part in ("-c", one)), *args]
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(command, check=True, capture_output=True, env=env).stdout


@pytest.mark.parametrize("quoted", ["true", "false"])
def test_what_git_writes(tmp_path: Path, quoted: str) -> None:
    folder = tmp_path / "work"
    folder.mkdir()
    git(folder, "init", "-q")
    text = "".join(f"line {number}\n" for number in range(30))
    for name in ("both b/both", "moved", "moved and edited", "mode", "to link", "gone"):
        write(folder, name, f"{name}\n{text}")
    write(folder, "signs", "-- x\nold\n\nend")
    write(folder, "é\t\"q\"\\", "one\n")
    write(folder, "image", b"\0one")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "x")
    (folder / "moved").rename(folder / "moved é")
    (folder / "moved and edited").rename(folder / "new name")
    write(folder, "new name", f"moved and edited\n{text}more\n")
    write(folder, "both b/both", f"{text}more\n")
    write(folder, "signs", "++ x\nold\n\nend\n")
    write(folder, "é\t\"q\"\\", b"\xff\x0c\xe2\x80\xa8two\r\n")
    write(folder, "image", b"\0two")
    write(folder, "empty", "")
    (folder / "mode").chmod(0o755)
    for name in ("to link", "gone"):
        (folder / name).unlink()
    (folder / "to link").symlink_to("gone")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "y")
    args = ["-c", f"core.quotePath={quoted}", "diff"]
    found = list(reader.changed(git(folder, *args, "HEAD~", "HEAD").decode(errors="replace")))
    assert sorted((one.path, one.kind, one.was, one.binary, one.added, one.removed) for one in found) == sorted([
        ("both b/both", "", "", False, 1, 1),
        ("empty", "added", "", False, 0, 0),
        ("gone", "deleted", "", False, 0, 31),
        ("image", "", "", True, 0, 0),
        ("mode", "", "", False, 0, 0),
        ("moved é", "renamed", "moved", False, 0, 0),
        ("new name", "renamed", "moved and edited", False, 1, 0),
        ("signs", "", "", False, 2, 2),
        ("to link", "deleted", "", False, 0, 31),
        ("to link", "added", "", False, 1, 0),
        ("é\t\"q\"\\", "", "", False, 1, 1),
    ])  # fmt: skip
    lines = {one.path: one.lines for one in found}
    assert lines["signs"] == [
        Line("@", "@@ -1,4 +1,4 @@"), Line("-", "-- x", 1), Line("+", "++ x", None, 1),
        Line(" ", "old", 2, 2), Line(" ", "", 3, 3), Line("-", "end", 4),
        Line("\\", "\\ No newline at end of file"), Line("+", "end", None, 4),
    ]  # fmt: skip
    assert lines["é\t\"q\"\\"] == [
        Line("@", "@@ -1 +1 @@"), Line("-", "one", 1), Line("+", "\ufffd\x0c\u2028two\r", None, 1),
    ]  # fmt: skip


def test_lines_and_counts() -> None:
    assert list(reader.changed(CHANGE)) == [File("a.py", "", "", False, 3, 2, LINES)]
    # Git can leave out the space of an empty line, and can find copies.
    [one] = reader.changed(changed(" four", ""))
    assert one.lines and one.lines[5] == Line(" ", "", 3, 4)
    empty = "diff --git a/a b/a\ndeleted file mode 100644\nindex e69de29..0000000\n"
    assert list(reader.changed(empty)) == [File("a", "deleted", "", False, 0, 0, [])]
    copy = "diff --git a/a b/b\nsimilarity index 100%\ncopy from a\ncopy to b\n"
    assert list(reader.changed(copy)) == [File("b", "copied", "a", False, 0, 0, [])]


def test_large_patches_are_refused_soon_enough() -> None:
    size = 2_000_001
    for content in (
        "diff --git a/" + " b/" * size + "\n",
        'diff --git "a/' + "\\" * size + '" "b/' + "\\" * size + '"\nold mode 1\nnew mode 2\n',
        "diff --git a/x b/x\n--- " + "a" * size, "@@ " * size, "\n" * size,
    ):  # fmt: skip
        with pytest.raises(Broken):
            list(reader.changed(content))


def test_the_buttons(client: TestClient, repo: Path) -> None:
    rename = "diff --git a/o  p b/n\nsimilarity index 100%\nrename from o  p\nrename to n\n"
    quoted = MODE.replace("a/run", '"a/\\303\\251\\n"').replace("b/run", '"b/\\303\\251\\n"')
    patch(repo, rename + CHANGE + DELETED + LINKED + quoted)
    assert list(files(client)) == [
        "n (renamed from o  p)", "a.py", "gone.py (deleted)", "gone.py (added)", "é\n",
    ]  # fmt: skip
    assert '<div class="part files" role="group" aria-label="Changed files">' in panel(client)
    assert OURS[".files .btn"]["white-space"] == "pre-wrap"


# AC-8 is checked in files(): one file is shown, and its button is pressed.


def test_choosing_a_file() -> None:
    assert OURS[".files [aria-pressed=true]"]["background"] == "var(--sf2)"
    assert OURS["[hidden]"] == {"display": "none!important"}
    assert 'setAttribute("aria-pressed"' in SCRIPT and ".scrollIntoView()" in SCRIPT


# AC-9


def test_the_lines(client: TestClient, repo: Path) -> None:
    patch(repo, changed("+y\n", "+a\rb\n"))
    assert rows(files(client)["a.py"]) == [
        "@@ -1,3 +1,4 @@ def f():",
        ("", "1", "1", "", "one"),
        ("bad", "2", "", "−", "two"),
        ("ok", "", "2", "+", "2"),
        ("ok", "", "3", "+", "  <b>"),
        ("", "3", "4", "", "four"),
        "@@ -20 +21 @@",
        ("bad", "20", "", "−", "x"),
        "\\ No newline at end of file",
        ("ok", "", "21", "+", "a\rb"),
    ]
    assert "a&#13;b" in panel(client)  # HTML turns a bare one into a new line
    assert OURS[".lines .mono"]["white-space"] == "pre"


# AC-10


def test_files_without_lines(client: TestClient, repo: Path) -> None:
    patch(repo, added("a", 1500) + added("b", 1501) + BINARY + MODE)
    a, b, image, mode = files(client).values()
    assert len(rows(a)) == 1501
    assert plain(f"<p>{b}") == "b : 1500 added, 0 removed. This file has too many lines to show."
    assert plain(f"<p>{image}") == "p.png : binary"
    assert plain(f"<p>{mode}") == "No lines changed."


# AC-12, AC-13, AC-14


def test_where_findings_appear(client: TestClient, repo: Path) -> None:
    def finding(line: int, message: str, file: str = "a.py", kind: str = "blocking") -> dict[str, Any]:
        return {"severity": kind, "file": file, "line": line, "message": message}

    patch(repo, CHANGE + DELETED + BINARY + added("big", 1501), 2)
    here = [finding(3, "one"), finding(4, "two", kind="advisory"), finding(3, "three")]
    above = [finding(0, "none"), finding(9, "hidden"), finding(1, "x", "gone.py")]
    other = [finding(1, "image", "p.png"), finding(1, "large", "big"), finding(1, "s3cret", "./a.py")]
    review(repo, 2, "approver", findings=[finding(3, "last")])
    review(repo, 2, "code", findings=here + above + other)
    review(repo, 1, "security", findings=[finding(3, "first")])
    review(repo, 2, "ux", sha=OLD, findings=[finding(3, "s3cret")])
    found = files(client)
    assert rows(found["a.py"])[4:10] == [
        ("ok", "", "3", "+", "  <b>"),
        "Security reviewer: blocking · first",
        "Code reviewer: blocking · one",
        "Code reviewer: blocking · three",
        "Approver: blocking · last",
        ("", "3", "4", "", "four"),
    ]
    assert rows(found["a.py"])[10] == "Code reviewer: not blocking · two"
    assert notes(found["a.py"]) == [
        "Code reviewer: blocking · none", "Code reviewer: line 9 · blocking · hidden",
    ]  # fmt: skip
    assert notes(found["gone.py (deleted)"]) == ["Code reviewer: line 1 · blocking · x"]
    assert notes(found["p.png"]) == ["Code reviewer: line 1 · blocking · image"]
    assert notes(found["big"]) == ["Code reviewer: line 1 · blocking · large"]
    assert "s3cret" not in panel(client)


# AC-12, AC-15, AC-19


def test_a_path_that_is_listed_twice(client: TestClient, repo: Path) -> None:
    review(repo, 1, findings=[{**FINDING, "file": "gone.py", "line": 1}] * 2)
    for content in (DELETED + LINKED, LINKED + DELETED):
        patch(repo, content)
        found = files(client)
        assert rows(found["gone.py (added)"])[2:4] == ["Code reviewer: blocking · Wrong"] * 2
        assert "Wrong" not in found["gone.py (deleted)"]
        ids = dict(re.findall(r'id="file-([^"]+)"[^>]*>gone.py \((\w+)\)', panel(client)))
        assert list(ids.values()) in (["deleted", "added"], ["added", "deleted"])
        [target] = [one for one, kind in ids.items() if kind == "added"]
        assert panel(client, "Review verdicts").count(f'href="#file-{target}"') == 2
        unique(client)


def unique(client: TestClient) -> set[str]:
    ids = re.findall(r'\sid="([^"]+)"', client.get(PAGE).text)
    assert len(ids) == len(set(ids))
    return set(ids)


def test_links_from_findings(client: TestClient, repo: Path) -> None:
    patch(repo, CHANGE)
    review(repo, 1, findings=[FINDING, {**FINDING, "line": 0}, {**FINDING, "file": "b.py"}])
    review(repo, 1, "ux", sha=OLD)
    [target] = re.findall('id="(file-[^"]+)"', panel(client))
    found = panel(client, "Review verdicts")
    assert re.findall("<a .*?</a>", found) == [
        f'<a id="finding-code-1" href="#{target}">a.py:3</a>',
        f'<a id="finding-code-2" href="#{target}">a.py</a>',
    ]
    assert "b.py:3 · blocking" in found and "a.py:3 · blocking" in found


def test_ids_stay_the_same(client: TestClient, repo: Path) -> None:
    def ids() -> dict[str, str]:
        unique(client)
        return {name: one for one, name in re.findall(r'id="file-([^"]+)"[^>]*>([^ <]+)', panel(client))}

    patch(repo, CHANGE + BINARY)
    before = ids()
    patch(repo, MODE + BINARY + DELETED + CHANGE)
    after = ids()
    assert before.items() <= after.items() and len(after) == 4
    assert all(re.fullmatch("[0-9a-f]{32}", one) for one in after.values())


# AC-17


def test_where_the_panel_is(client: TestClient, repo: Path) -> None:
    patch(repo, CHANGE)
    (repo / EVENTS).mkdir(parents=True)
    found = page(client)
    assert "Stages and activity cannot be shown." in found
    area = found.split('<div id="task">')[1]
    pair = area.split('<div class="pair">')[1].split("</section>\n</div>")[0]
    assert re.findall('<section [^>]*aria-label="([^"]+)"', pair) == ["Review verdicts", "Diff"]
    assert area.index('aria-label="Diff"') < area.index('aria-label="Checks"')
    assert OURS[".pair"]["flex-wrap"] == "wrap"


# AC-18, AC-20


def test_text_is_escaped(client: TestClient, repo: Path) -> None:
    bad = "<img src=x onerror=alert(1)>&'</div>"
    review(repo, 1, findings=[{**FINDING, "file": bad, "line": 2, "message": bad}])
    patch(repo, added(bad, 3).replace("+x\n", f"+{bad}\n").replace(" @@\n", f" @@ {bad}\n"), sha=SHA)
    response = client.get(PAGE)
    found = response.text
    # The button, the label, the hunk, two lines and the note; the file and message in the verdict
    assert "<img" not in found and found.count("&lt;img src=x") == 8
    assert not re.search(r"<style|\sstyle=|<script(?! src=)|https?://", found)
    assert not any("img" in one for one in unique(client))


def test_the_diff_is_not_kept(
    client: TestClient, repo: Path, data_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    for end, shown in (("", 1), ("s3cret", 0)):
        patch(repo, changed("+y", "+s3cret") + end)
        assert client.get(PAGE).text.count("s3cret") == shown
    assert "s3cret" not in caplog.text
    kept = [file for file in data_folder.rglob("*") if file.is_file()]
    assert kept and not any(b"s3cret" in file.read_bytes() for file in kept)


# AC-21, AC-22, AC-23: how the script and the style sheet are written. A person checks the effect.


def test_the_choice_and_the_scroll_position_are_kept(client: TestClient, repo: Path) -> None:
    for part in ("[aria-pressed=true]", "scrollLeft", "choose(button)"):
        assert part in SCRIPT
    assert OURS[".lines"]["overflow-x"] == "auto" and OURS[".pair>*"]["min-width"] == "0"
    patch(repo, CHANGE)
    assert re.search(
        r'<div class="lines" id="lines-\w+" role="region" aria-label="Lines of a.py" tabindex="0">',
        panel(client),
    )


def test_names_are_those_of_the_reviewers() -> None:
    assert tuple(NAMES) == reader.REVIEWERS and CHECKS["sha"] == SHA
