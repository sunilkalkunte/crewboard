"""The spec view: what it reads, how it places and formats a spec. Numbers are of the F11 spec.

What happens only in the browser was left to a person.
"""

import html
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import reader
from app.reader import Problem, Spec, watch
from app.spec import LEVELS
from app.views import STATES, WHY
from tests.test_access import new_client, sign_in
from tests.test_board import SPEC, registered, save
from tests.test_repos import text
from tests.test_setup import EVENTS, MIB, STATUS, not_root, write
from tests.test_shell import CSS, OURS, Outline

TASK = "/repos/1/tasks/001-a"
PAGE = f"{TASK}/spec"
ROOT = Path(__file__).parent.parent
SCRIPT = (ROOT / "app/static/live.js").read_text()
ABSENT, EMPTY = "Not in this spec.", "This section is empty."
NO_RISK = "Risk not recorded in spec.md"
MAIN = ["Your goal", "Acceptance criteria", "Summary", "Out of scope", "UI", "Decisions"]
SIDE = ["Risk", "Size", "Open questions"]
WHOLE = """---
id: 001-a
status: draft
risk: high
---

# Add export

## Open questions

None

## Extra

More

## Size

About 10

## Risk

Because

## Decisions

Chosen

## UI

A page

## Out of scope

Much

## Summary

Short

## Acceptance criteria

- AC-1: First
- AC-2: Uses `code`

## Requirement

Do it
"""


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


@pytest.fixture
def repo(client: TestClient, tmp_path: Path) -> Path:
    return registered(client, tmp_path / "ledger-web")


def show(client: TestClient, repo: Path, spec: str | bytes, **changes: object) -> str:
    save(repo, spec=spec, **changes)
    return page(client)


def page(client: TestClient) -> str:
    response = client.get(PAGE)
    assert response.status_code == 200
    return response.text.split("</header>")[1]


def title(page: str) -> str:
    [found] = re.findall(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL)
    return html.unescape(re.sub("<[^>]*>", "", found))


def cards(page: str, part: str = "main") -> list[tuple[str, str]]:
    """The heading and the content of each card in a column."""
    main, side = page.split('<aside class="spec-side"')
    return re.findall(
        r'<section class="card">\s*<h2[^>]*>(.*?)</h2>(.*?)</section>',
        main if part == "main" else side,
        re.DOTALL,
    )


def plain(part: str) -> str:
    return text(f"</header>{part}")


def body(client: TestClient, repo: Path, content: str) -> str:
    """How the content of a Summary is shown."""
    found = dict(cards(show(client, repo, f"## Summary\n{content}")))["Summary"]
    [part] = re.findall(r'<div class="spec-part reading">(.*)</div>', found, re.DOTALL)
    return part


def elements(part: str) -> list[tuple[str, str]]:
    return [
        (tag, html.unescape(re.sub("<[^>]*>", "", inner)))
        for tag, inner in re.findall(r'<(\w+) class="text[^"]*">(.*?)</\1>', part, re.DOTALL)
    ]


# AC-1


@pytest.mark.parametrize("state", STATES)
def test_the_link_on_task_detail(client: TestClient, repo: Path, state: str) -> None:
    save(repo, state=state)
    link = f'<a class="btn" id="to-spec" href="{PAGE}">Spec</a>'
    assert link in client.get(TASK).text
    (repo / SPEC).mkdir()
    assert link in client.get(TASK).text
    # Only the row of a spec that waits for approval leads straight to the spec.
    board = client.get("/").text
    assert f'href="{TASK}"' in board and (PAGE in board) == (state == "awaiting_approval")


# AC-2


def test_who_and_what_is_refused(client: TestClient, repo: Path) -> None:
    save(repo, spec=WHOLE)
    for path in ("/repos/9/tasks/001-a/spec", "/repos/1/tasks/002-b/spec", "/repos/1/tasks/A/spec"):
        assert client.get(path).status_code == 404
    write(repo, STATUS, "{")
    assert client.get(PAGE).status_code == 404
    (repo / STATUS).unlink()
    assert client.get(PAGE).status_code == 404
    save(repo)
    client.cookies.clear()
    response = client.get(PAGE)
    assert (response.status_code, response.headers["location"]) == (303, "/sign-in")


# AC-3


def test_the_header_and_links(client: TestClient, repo: Path) -> None:
    save(repo, spec=WHOLE)
    whole = client.get(PAGE).text
    assert "<title>Crewboard: 001-a spec</title>" in whole
    assert re.search(r'href="/" aria-current="page">Board</a>', whole)
    found = page(client)
    assert '<a id="to-board" href="/">Board</a>' in found
    assert f'<a id="to-task" href="{TASK}">001-a</a>' in found
    assert "Board / 001-a · ledger-web · History Add export In review" in plain(found)
    assert '<a class="btn" id="back-to-board" href="/">Back to board</a>' in found.split("<aside")[1]


# AC-4


def test_what_is_opened(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(repo, spec=WHOLE)
    write(repo, EVENTS, "x")
    write(repo, ".factory/001-a/round-1/checks.json", "{}")
    folders: dict[int, str] = {}
    opened = []
    threads = set()
    real = os.open

    def record(path: str, flags: int, *args: int, dir_fd: int | None = None) -> int:
        fd = real(path, flags, *args, dir_fd=dir_fd)
        folders[fd] = os.path.normpath(os.path.join(folders.get(dir_fd or -1, "/"), path))
        if folders[fd].startswith(f"{repo}/"):
            opened.append(folders[fd].removeprefix(f"{repo}/"))
            threads.add(threading.get_ident())
        return fd

    async def loop() -> int:
        return threading.get_ident()

    client.app.app.add_api_route("/loop", loop)  # type: ignore[attr-defined]
    monkeypatch.setattr(os, "open", record)
    for _ in range(2):
        page(client)
    monkeypatch.undo()
    assert set(opened) == {".factory", ".factory/001-a", STATUS, SPEC}
    assert opened.count(SPEC) == 4  # for the page and for the badge, each time
    assert client.get("/loop").json() not in threads


def test_the_size_limit_and_the_reader_call(repo: Path) -> None:
    path = str(repo)
    assert reader.task_spec(path, "001-a") == "missing"
    assert reader.task_spec(path, "../x") == Problem(None, "invalid_id")
    write(repo, SPEC, "missing")
    assert reader.task_spec(path, "001-a") == Spec("missing")
    write(repo, SPEC, b"x" * MIB)
    assert reader.task_spec(path, "001-a") == Spec("x" * MIB)
    write(repo, SPEC, b"x" * (MIB + 1))
    assert reader.task_spec(path, "001-a") == Problem(SPEC, "too_large")


# AC-5


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("# One\n# Two", "One"),
        ("---\nrisk: low\n# No\n---\n\ntext\n# Yes", "Yes"),
        (f"# {'x' * 500}", "x" * 500),
        ("```\n# No\n```\n# Yes", "Yes"),
        ("## Summary\n# No", "001-a"),
        ("## Other\n# No", "001-a"),
        ("# \n# Second", "001-a"),
        ("#No\n ## x\n  # No", "001-a"),
        ("---\nrisk: low\n# No", "001-a"),
        ("text", "001-a"),
        ("# <b> & `code`", "<b> & code"),
    ],
)
def test_the_title(client: TestClient, repo: Path, spec: str, expected: str) -> None:
    assert title(show(client, repo, spec)) == expected


@pytest.mark.parametrize("state", STATES)
def test_the_chip(client: TestClient, repo: Path, state: str) -> None:
    _, label, kind = STATES[state]
    found = show(client, repo, WHOLE, state=state)
    assert f'<span class="chip {kind}">{label}</span>' in found
    assert "draft" not in found


def test_the_rule_for_other_titles_is_unchanged(client: TestClient, repo: Path) -> None:
    save(repo, spec="```\n# Fenced\n```")
    assert "Fenced" in client.get("/").text and "Fenced" in client.get(TASK).text


# AC-6, AC-7


@pytest.mark.parametrize(
    ("front", "expected"),
    [
        ("---\nrisk: low\n---\n", "low"),
        ("---\nid: x\nrisk:high  \n---", "high"),
        ("---\r\nrisk: low\r\n---\r\n", "low"),
        ("---\nrisk: low\n", ""),
        ("---\nid: x\n---\nrisk: low\n", ""),
        ("---\nrisk: low\nrisk: low\n---\n", ""),
        ("---\nrisk: medium\n---\n", ""),
        ("---\nrisk: Low\n---\n", ""),
        ("---\n  risk: low\n---\n", ""),
        ("\n---\nrisk: low\n---\n", ""),
        ("risk: low\n", ""),
    ],
)
@pytest.mark.parametrize("recorded", ["low", "high", None])
def test_the_risk(
    client: TestClient, repo: Path, front: str, expected: str, recorded: str | None
) -> None:
    [(name, found), *_] = cards(show(client, repo, front, risk=recorded), "side")
    assert name == "Risk"
    shown = plain(found)
    if expected:
        bars = "b3" if expected == "high" else "b1"
        assert f'<span class="bars {bars}"' in found and shown.startswith(f"{expected} risk")
    else:
        assert "bars" not in found and shown.startswith(NO_RISK)
    note = f"status.json records {recorded} risk."
    assert ("status.json records" in shown) == (note in shown) == (recorded not in (expected, None))


# AC-8, AC-9, AC-10


def test_the_order(client: TestClient, repo: Path) -> None:
    found = show(client, repo, WHOLE)
    assert [(name, plain(part)) for name, part in cards(found)] == [
        ("Your goal", "Do it"), ("Acceptance criteria", "AC-1: First AC-2: Uses code"),
        ("Summary", "Short"), ("Out of scope", "Much"), ("UI", "A page"),
        ("Decisions", "Chosen"), ("Extra", "More"),
    ]  # fmt: skip
    side = [(name, plain(part)) for name, part in cards(found, "side")]
    assert side == [
        ("Risk", "high risk status.json records low risk. Because"), ("Size", "About 10"),
        ("Open questions", "None"),
    ]  # fmt: skip
    assert "Before the first section" not in found


def test_missing_and_empty_sections(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "# Title")
    assert [name for name, _ in cards(found)] == MAIN
    assert [name for name, _ in cards(found, "side")] == SIDE
    assert found.count(ABSENT) == 9 and EMPTY not in found
    names = ["Requirement", *MAIN[1:], *SIDE, "Other"]
    found = show(client, repo, "\n \n".join(f"## {name}  " for name in names))
    assert found.count(EMPTY) == 10 and ABSENT not in found


def test_nothing_is_dropped(client: TestClient, repo: Path) -> None:
    spec = (
        "above\n# Title\n# Second\n## Zeta\nz\n## Summary\none\n# inside\n## summary\nlower\n"
        "##  UI\nspaces\n## Summary \ntwo\n## Zeta\nagain\n## \nunnamed\n##UI\n## Size:\ncolon"
    )
    found = show(client, repo, spec)
    [above] = re.findall(r'aria-label="Before the first section">(.*?)</section>', found, re.DOTALL)
    assert plain(above) == "above # Second"
    main = [(name.strip(), plain(part)) for name, part in cards(found)]
    assert main[2] == ("Summary", "one # inside two")
    assert main[6:] == [
        ("Zeta", "z"), ("summary", "lower"), ("UI", "spaces"), ("Zeta", "again"),
        ("##", "unnamed ##UI"), ("Size:", "colon"),
    ]  # fmt: skip
    found = show(client, repo, "# \ntext")
    assert elements(found.split("Before the first section")[1])[0] == ("p", "# \ntext")


def words(line: str) -> str:
    return re.sub(r"^\s*(?:[-*+]|#{2,6})\s+|[`\s]", "", line)


def test_a_real_spec_is_shown_in_full(client: TestClient, repo: Path) -> None:
    for spec in (WHOLE, (ROOT / "docs/architecture.md").read_text(), (ROOT / "docs/backlog.md").read_text()):
        found = show(client, repo, spec)
        shown = re.sub(r"[`\s]", "", plain(found))
        body = spec.split("\n---\n", 1)[-1] if spec.startswith("---") else spec
        for line in body.split("\n"):
            if line != "## Requirement":
                assert words(line.removeprefix("# ")) in shown, line


# AC-11


def test_fences(client: TestClient, repo: Path) -> None:
    for start, end in [
        ("```", "```"), ("~~~~ py", "~~~~~  "), ("  ```py", "   ```"), ("- ```", "  ```"),
        ("1. - ```", "     ```"), ("```", "``\n~~~\n``` x\n        ```\n```"),
    ]:  # fmt: skip
        found = show(client, repo, f"## Summary\n{start}\n## UI\n{end}\n## Size\nshort")
        main = dict(cards(found))
        assert "## UI" in main["Summary"] and ABSENT in main["UI"], start
        assert plain(dict(cards(found, "side"))["Size"]) == "short", start
    found = show(client, repo, "## Summary\n```a```\n`` ` ``\n## UI\nnot fenced")
    assert plain(dict(cards(found))["UI"]) == "not fenced"
    found = show(client, repo, "## Summary\n```\n\n\n## UI\n- x\n### y\n\n## Size")
    assert found.count(ABSENT) == 8
    assert elements(dict(cards(found))["Summary"]) == [
        ("pre", "```\n\n\n## UI\n- x\n### y\n\n## Size")
    ]


def test_front_matter_that_never_ends(client: TestClient, repo: Path) -> None:
    found = show(client, repo, "---\nrisk: low\nid: x\n# Title\n\n## Summary\nshort")
    assert title(found) == "001-a" and NO_RISK in found
    above = elements(found.split("Before the first section")[1])[0]
    assert above == ("p", "---\nrisk: low\nid: x\n# Title")
    assert plain(dict(cards(found))["Summary"]) == "short"


# AC-12, AC-13, AC-14, AC-15


def test_paragraphs_and_subheadings(client: TestClient, repo: Path) -> None:
    found = body(client, repo, "one\n  two  \n\nthree\n### Four `x`\nfive\n###### Six\n#7\n####### 8")
    assert elements(found) == [
        ("p", "one\n  two  "), ("p", "three"), ("h3", "Four x"), ("p", "five"), ("h6", "Six"),
        ("p", "#7\n####### 8"),
    ]  # fmt: skip
    assert OURS[".text"] == {"white-space": "pre-wrap", "overflow-wrap": "anywhere"}


def outline(part: str) -> list[str]:
    """The lists of a text: "<" and ">" for each, and the number and text of each item."""
    tokens = re.findall(r"<(ul|ol) |</(ul|ol)>|<li>(?:<span>(.*?)</span>)?|<p[^>]*>(.*?)</p>", part, re.DOTALL)
    return [("<" * bool(a) + ">" * bool(b) + c + d) for a, b, c, d in tokens if a or b or c or d]


def test_lists(client: TestClient, repo: Path) -> None:
    found = body(client, repo, "text\n- a\n  more\n\n  second\n  * b\n    - c\n  + d\n- e\nend")
    assert outline(found) == [
        "text", "<", "a\nmore", "second", "<", "b", "<", "c", ">", "d", ">", "e", ">", "end",
    ]  # fmt: skip
    found = body(client, repo, "3. a\n3) b\n   - c\n007. d\n- e\n\t- f\n1234567890. g")
    assert outline(found) == [
        "<", "3.", "a", "3)", "b", "<", "c", ">", "007.", "d", ">", "<", "e", "<", "f", ">", ">",
        "1234567890. g",
    ]  # fmt: skip
    assert OURS[".spec-part ol"]["list-style"] == "none"
    found = body(client, repo, "- a\n  - b\n  back\n- \n-x\n- ### h\n  | 1 |  `2` |\n  |---|")
    assert outline(found)[:6] == ["<", "a", "<", "b", ">", "back"]
    assert ("h3", "h") in elements(found) and ("p", "-x") in elements(found)


def test_tables_and_fences_in_items(client: TestClient, repo: Path) -> None:
    found = body(client, repo, "- a\n  | 1 |  `2` |\n  |---|---|\n  ```\n    x\n\n  - y\n  ```\n  b\n- c")
    assert elements(found) == [
        ("p", "a"), ("pre", "| 1 |  `2` |\n|---|---|"), ("pre", "```\n  x\n\n- y\n```"),
        ("p", "b"), ("p", "c"),
    ]  # fmt: skip


def test_deep_lists(client: TestClient, repo: Path) -> None:
    lines = [f"{'  ' * level}- x{level}" for level in range(14)]
    found = body(client, repo, "\n".join([*lines, "                  - ten", "  - two", "- one"]))
    depth, levels = 0, {}
    for token in outline(found):
        depth += (token == "<") - (token == ">")
        levels[token] = depth
    assert [levels[f"x{level}"] for level in range(14)] == [*range(1, 11), 10, 10, 10, 10]
    assert (levels["ten"], levels["two"], levels["one"]) == (10, 2, 1) and LEVELS == 10


def test_inline_code(client: TestClient, repo: Path) -> None:
    def codes(line: str) -> list[str]:
        found = body(client, repo, line)
        shown = re.findall(r'<code class="mono">(.*?)</code>', found)
        assert elements(found)[0][1] == re.sub("(?<!`)`([^`\n]+)`(?!`)", r"\1", line)
        return [html.unescape(one) for one in shown]

    assert codes("a `b` and ` c <d> ` e") == ["b", " c <d> "]
    assert codes("`a` and `b") == ["a"]
    assert codes("one ` here\nand ` there") == []
    assert codes("``a` `` ```b") == []


def test_everything_else_is_as_written(client: TestClient, repo: Path) -> None:
    for content in (
        "> quote  **bold** *it* _x_", "[a](https://x.example) ![i](/i.png) <https://y.example>",
        "<!-- hidden\n  comment -->", "<details><b>x</b></details>", "&amp; &lt;", "a\n---\n***",
        "x" * 3000, "-", "https://z.example", "    indented\n\ttab", "\u202e\u2028\x0b x",
    ):  # fmt: skip
        assert elements(body(client, repo, content)) == [("p", content)]


# AC-16


def test_text_is_escaped(client: TestClient, repo: Path, data_folder: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    bad = "<img src=x onerror=alert(1)>\"&' s3cret"
    spec = "\n".join(
        [bad, f"# {bad}", f"## {bad}", f"### {bad}", f"- {bad}", f"1. {bad}", f"`{bad}`",
         f"| {bad}", "```", bad, "</pre><script>s3cret</script>"]
    )  # fmt: skip
    save(repo, spec=spec)
    response = client.get(PAGE)
    found = response.text
    assert "<img" not in found and found.count("&lt;img src=x") == 9
    assert not re.search(r"<style|\sstyle=|<script(?! src=)|https?://", found)
    assert not any("img" in (attributes.get("id") or "") for _, attributes, _ in Outline(found).found)
    # Only links to Crewboard's own pages.
    links = re.findall(r'href="([^"]*)"', found.split("</header>")[1])
    assert links == ["/", TASK, "/audit?task=1-001-a", "/"]
    assert response.headers["content-security-policy"] == client.get("/").headers["content-security-policy"]
    assert "s3cret" not in caplog.text
    files = [file for file in data_folder.rglob("*") if file.is_file()]
    assert files and not any(b"s3cret" in file.read_bytes() for file in files)


def test_ids_are_unique(client: TestClient, repo: Path) -> None:
    save(repo, spec=WHOLE)
    ids = re.findall(r'\sid="([^"]+)"', client.get(PAGE).text)
    assert len(ids) == len(set(ids))


# AC-17

LONG = {
    "levels": "\n".join(" " * level + "- x" for level in range(1440)),
    "tabs": "\n".join("\t" * level + "1. x" for level in range(1440)),
    "markers": "- " * (MIB // 2),
    "items": "- x\n" * (MIB // 4),
    "numbers in items": ("- x\n  1. y\n" * MIB)[:MIB],
    "ticks": "`" * (MIB - 1) + "a",
    "ticks that end": "`" * (MIB - 2) + "a`",
    "single ticks": "` " * (MIB // 2),
    "ticks on lines": "`\n" * (MIB // 2),
    "fences": "```\n" * (MIB // 4 - 1) + "```",
    "long fence": "~" * (MIB // 2) + "\n" + "~" * (MIB // 2 - 1),
    "lines in a long fence": "~" * (MIB // 2) + "\n" * (MIB // 2),
    "spaces": "### " + " " * (MIB - 4),
    "paragraphs": "a\n\n" * (MIB // 3),
    "sections": "## a\n" * (MIB // 5),
    "front matter": "---\n" + "risk: low\n" * (MIB // 10),
    "control characters": "".join(map(chr, range(0x300))) * 100,
}


@pytest.mark.parametrize("name", LONG)
def test_any_spec_gives_the_page(client: TestClient, repo: Path, name: str) -> None:
    assert len(LONG[name].encode()) <= MIB
    began = time.monotonic()
    show(client, repo, LONG[name])
    assert time.monotonic() - began < 20  # the browser waits 30 seconds


def test_windows_line_endings(client: TestClient, repo: Path) -> None:
    spec = WHOLE + "\n- a\n\n  b\n```\n## x\n```\n## \n| t |\n"
    assert show(client, repo, spec) == show(client, repo, spec.replace("\n", "\r\n"))


# AC-18


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("missing", "There is no file at this path."),
        ("link", WHY["link"]),
        ("folder", WHY["not_file"]),
        ("fifo", WHY["not_file"]),
        ("large", WHY["too_large"]),
        ("empty", WHY["empty"]),
        ("bytes", WHY["not_text"]),
        pytest.param("closed", WHY["unreadable"], marks=not_root),
    ],
)
def test_a_spec_that_cannot_be_used(
    client: TestClient, repo: Path, kind: str, reason: str
) -> None:
    save(repo, risk="high")
    file = repo / SPEC
    if kind == "link":
        file.symlink_to(write(repo, "real.md", "# s3cret"))
    elif kind == "folder":
        file.mkdir()
    elif kind == "fifo":
        os.mkfifo(file)
    elif kind != "missing":
        contents = {"large": b"# s3cret".ljust(MIB + 1), "empty": b"", "bytes": b"# s3cret\xff"}
        write(repo, SPEC, contents.get(kind, b"# s3cret"))
    if kind == "closed":
        file.chmod(0)
    found = page(client)
    assert title(found) == "001-a" and "Board / 001-a · ledger-web · History 001-a In review" in plain(found)
    assert f"{SPEC} {reason}" in plain(found) and "Back to board" in found
    assert "s3cret" not in found and "<h2" not in found and "risk." not in found
    assert NO_RISK not in found and "high risk" not in found and "bars" not in found


# AC-19, AC-20, AC-21, AC-22: a person checks the effect in the browser.


def test_the_page_is_one_area(client: TestClient, repo: Path) -> None:
    for spec in (WHOLE, b"\xff"):
        found = show(client, repo, spec)
        main = found.split('<main id="main" tabindex="-1">')[1].split("</main>")[0].strip()
        assert main.startswith('<div id="spec">') and main.endswith("</div>")
        [note] = re.findall(r'<p[^>]* id="stale"[^>]* hidden>(.*?)</p>', found)
        assert note == "This task can no longer be read. What is shown may be out of date."
    assert '"#board, #inbox, #task, #spec"' in SCRIPT
    assert OURS["#spec"]["display"] == "contents"


@not_root
def test_a_spec_that_can_be_read_again_is_a_change(client: TestClient, repo: Path) -> None:
    save(repo, spec=WHOLE)
    before = watch(str(repo))
    (repo / SPEC).chmod(0)
    closed = watch(str(repo))
    assert closed != before and WHY["unreadable"] in page(client)
    (repo / SPEC).chmod(0o600)
    assert watch(str(repo)) != closed and title(page(client)) == "Add export"


def test_the_columns_wrap() -> None:
    assert OURS[".pair"]["flex-wrap"] == "wrap"
    added = CSS.split(".spec-main,")[1]
    assert "overflow:" not in added and "height:" not in added
