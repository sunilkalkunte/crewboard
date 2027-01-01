"""Turns one task's spec into what the spec view shows. All text in it is untrusted."""

import re
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from app import reader
from app.reader import FRONT_MATTER, Status
from app.store import Repo
from app.views import STATES, WHY

# section: its heading on the page
MAIN = {
    "Requirement": "Your goal",
    "Acceptance criteria": "Acceptance criteria",
    "Summary": "Summary",
    "Out of scope": "Out of scope",
    "UI": "UI",
    "Decisions": "Decisions",
}
SIDE = {name: name for name in ("Risk", "Size", "Open questions")}
LEVELS = 10  # of nested lists
RISK = re.compile("^risk:(.*)$", re.MULTILINE)
# A fence can follow the marker of a list item.
FENCE = re.compile(r"[ \t]*+(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]++)*+(`{3,}+(?!.*`)|~{3,}+)")
ITEM = re.compile(r"[ \t]*([-*+]|[0-9]{1,9}[.)])[ \t]+(.*)")
SUBHEADING = re.compile(r" {0,3}(#{3,6})[ \t]+(\S.*)")
CODE = re.compile("(?<!`)`([^`\n]+)`(?!`)")
Line = tuple[str, str]  # its text, and "open" if it starts a fenced block or "in" if it is in one


class Block(NamedTuple):
    tag: str  # of its element: "p", "pre", "h3" to "h6", "ul" or "ol"
    lines: list[str]
    items: list["Item"]  # of a list

    @property
    def parts(self) -> list[str]:
        text = "\n".join(self.lines)
        return [text] if self.tag == "pre" else parts(text)


class Item(NamedTuple):
    number: str  # as written, "" for a bullet
    blocks: list[Block]


class Section(NamedTuple):
    heading: list[str]  # in parts
    texts: list[list[Block]]  # one for each time the spec has it


class View(NamedTuple):
    id: str
    repo: Repo
    label: str
    kind: str
    title: list[str]  # in parts
    reason: str = ""  # why the spec cannot be used
    risk: str = ""  # "" if the spec gives none
    recorded: str = ""  # the risk in status.json, if that differs
    before: tuple[Block, ...] = ()  # what is above the first section
    main: tuple[Section, ...] = ()
    side: dict[str, Section] | None = None  # by name


def view(repo: Repo, task_id: str) -> View | None:
    """Reads files, so not for the event loop. None: there is no such task, or no valid status."""
    status = reader.task(repo.path, task_id)
    if not isinstance(status, Status):
        return None
    _, label, kind = STATES[status.state]
    found = reader.task_spec(repo.path, task_id)
    shown = View(task_id, repo, label, kind, [task_id])
    if found == "missing":
        return shown._replace(reason="There is no file at this path.")
    if isinstance(found, reader.Problem):
        return shown._replace(reason=WHY[found.reason])

    text = found.text.replace("\r\n", "\n")
    front = FRONT_MATTER.match(text)
    closed = front[1] if front else None
    risks = [value.strip() for value in RISK.findall(closed or "")]
    risk = risks[0] if risks in (["low"], ["high"]) else ""
    body = text[front.end() :] if front and closed else text
    # Where the front matter never ends, all of it is shown as text.
    title, before, sections = split(body, titled=not front or bool(closed))

    def known(headings: dict[str, str]) -> dict[str, Section]:
        return {
            name: Section([heading], [blocks(lines) for other, lines in sections if other == name])
            for name, heading in headings.items()
        }

    others = [
        Section(parts(name.strip() or "##"), [blocks(lines)])
        for name, lines in sections
        if name not in MAIN and name not in SIDE
    ]
    recorded = status.risk if status.risk and status.risk != risk else ""
    return shown._replace(
        title=parts(title or task_id), risk=risk, recorded=recorded, before=tuple(blocks(before)),
        main=(*known(MAIN).values(), *others), side=known(SIDE),
    )  # fmt: skip


def split(body: str, titled: bool) -> tuple[str, list[Line], list[tuple[str, list[Line]]]]:
    """The title, what else is above the first section, and the sections as they are named."""
    title = ""
    before: list[Line] = []
    sections: list[tuple[str, list[Line]]] = []
    into = before
    for line, fence in fenced(body):
        if line.startswith("## ") and not fence:
            into = []
            sections.append((line[3:].rstrip(" "), into))
            continue
        if titled and not sections and not fence and line.startswith("# "):
            titled = False  # only the first one counts
            title = line[2:].strip()
            line = "" if title else line
        into.append((line, fence))
    return title, before, sections


def fenced(text: str) -> Iterator[Line]:
    fence, column = "", 0
    for line in text.split("\n"):
        if fence:
            yield line, "in"
            end = line.strip(" \t")
            # It may be indented by up to 3 more than the start, as in Markdown.
            same = len(end) >= len(fence) and not end.strip(fence[0])
            if same and indent(line) <= column + 3:
                fence = ""
        elif found := FENCE.match(line):
            fence, column = found[1], width(line[: found.start(1)])
            yield line, "open"
        else:
            yield line, ""


def blocks(lines: Iterable[Line]) -> list[Block]:
    """The paragraphs, subheadings, lists and verbatim blocks of a text."""
    found: list[Block] = []
    # The items that the next line can belong to: where their marker and text start, and their blocks
    items: list[tuple[int, int, list[Block]]] = []
    blank = False  # the line before is
    for line, fence in lines:
        if fence != "in":
            if not line.strip():
                blank = True
                continue
            item = ITEM.match(line)
            start = indent(line)
            # An item is below another if it is indented by at least 2 more.
            while items and start < items[-1][0] + (2 if item else 1):
                items.pop()
            if item:
                del items[LEVELS - 1 :]
                into = items[-1][2] if items else found
                number = item[1] if item[1][0].isdigit() else ""
                tag = "ol" if number else "ul"
                if not into or into[-1].tag != tag:
                    into.append(Block(tag, [], []))
                into[-1].items.append(Item(number, []))
                items.append((start, width(line[: item.start(2)]), into[-1].items[-1].blocks))
                line = item[2]
                if not line:
                    continue
        into = items[-1][2] if items else found
        if items and not (fence != "in" and item):
            line = dedent(line, items[-1][1])
        last = into[-1] if into and not blank else None
        if fence == "in":
            into[-1].lines.append(line)
        elif fence:
            into.append(Block("pre", [line], []))
        elif heading := SUBHEADING.match(line):
            into.append(Block(f"h{len(heading[1])}", [heading[2]], []))
        else:
            tag = "pre" if line.lstrip().startswith("|") else "p"  # a table keeps its columns
            if last and last.tag == tag:
                last.lines.append(line)
            else:
                into.append(Block(tag, [line], []))
        blank = False
    return found


def parts(text: str) -> list[str]:
    """Plain text and inline code in turn, starting with plain text."""
    return CODE.split(text)


def width(text: str) -> int:
    return len(text.expandtabs(4))


def indent(line: str) -> int:
    return width(line[: len(line) - len(line.lstrip(" \t"))])


def dedent(line: str, columns: int) -> str:
    """The line without that much of its indentation."""
    place = column = 0
    while column < columns and line[place : place + 1] in (" ", "\t"):
        column += 4 - column % 4 if line[place] == "\t" else 1
        place += 1
    return line[place:]
