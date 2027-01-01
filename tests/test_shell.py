"""The header, the themes and the stylesheet. The numbers are those of the F02 spec.

The colors and shapes are those of the v2 style sheet."""

import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.web import SCREENS
from tests.test_access import new_client, sign_in

ROOT = Path(__file__).parent.parent
CSS = (ROOT / "app/static/crewboard.css").read_text()
DESIGN = (ROOT / "design/project/Styles.dc.html").read_text().split("<style>")[1].split("</style>")[0]
FONTS = [
    ("IBM Plex Sans", "400", "IBMPlexSans-Regular"),
    ("IBM Plex Sans", "500", "IBMPlexSans-Medium"),
    ("IBM Plex Sans", "600", "IBMPlexSans-SemiBold"),
    ("IBM Plex Sans", "700", "IBMPlexSans-Bold"),
    ("IBM Plex Mono", "400", "IBMPlexMono-Regular"),
    ("IBM Plex Mono", "500", "IBMPlexMono-Medium"),
    ("IBM Plex Mono", "600", "IBMPlexMono-SemiBold"),
]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        sign_in(client)
        yield client


def rules(css: str) -> dict[str, dict[str, str]]:
    """Selector -> declarations, with the design's .cb wrapper and quote style taken out."""
    found: dict[str, dict[str, str]] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css.replace("'", '"').replace("/* v2 soft surface style */", "")):
        pairs = dict(pair.split(":", 1) for pair in body.split(";") if pair)
        for selector in selectors.split(","):
            selector = re.sub(r"^\.cb(?=\[)", ":root", selector.strip())
            found.setdefault(re.sub(r"^\.cb ", "", selector), {}).update(pairs)
    return found


# The design needs !important to beat its inline styles. The app has none to beat.
OURS = rules(CSS)
THEIRS = rules(DESIGN.replace("!important", ""))


class Outline(HTMLParser):
    """The elements of a page in order, as (tag, attributes, text)."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.found: list[tuple[str, dict[str, str | None], str]] = []
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.found.append((tag, dict(attrs), ""))

    def handle_data(self, data: str) -> None:
        if self.found and data.strip():
            tag, attrs, text = self.found[-1]
            self.found[-1] = (tag, attrs, text + data.strip())


# AC-1, AC-7, AC-8, AC-9


@pytest.mark.parametrize(("path", "name"), SCREENS.items())
def test_header(client: TestClient, path: str, name: str) -> None:
    page = client.get(path).text
    header = page.split("<header>")[1].split("</header>")[0]
    texts = [text.strip() for text in re.split(r"<[^>]*>", header) if text.strip()]
    assert texts == [
        "Skip to content", "Crewboard", "Board", "Inbox", "Audit", "Metrics", "Projects",
        "Dark theme", "Light theme", "Dana Okafor", "Sign out",
    ]  # fmt: skip
    links = [(attrs, text) for tag, attrs, text in Outline(header).found if tag == "a"]
    assert [(attrs["href"], text) for attrs, text in links[1:]] == list(SCREENS.items())
    assert [text for attrs, text in links if attrs.get("aria-current") == "page"] == [name]
    assert page.count("aria-current") == 1
    assert '<nav aria-label="Main">' in header
    assert re.search(r'<form[^>]* method="post" action="/sign-out">\s*<input[^>]* name="csrf"', header)
    assert "New task" not in page


def test_the_screens() -> None:
    assert SCREENS == {
        "/": "Board",
        "/inbox": "Inbox",
        "/audit": "Audit",
        "/metrics": "Metrics",
        "/projects": "Projects",
    }


@pytest.mark.parametrize(("path", "name"), SCREENS.items())
def test_titles_and_screens_that_are_not_built(client: TestClient, path: str, name: str) -> None:
    page = client.get(path).text
    assert f"<title>Crewboard: {name}</title>" in page
    heading = "Audit history" if path == "/audit" else name
    assert re.findall(r"<h1.*?</h1>", page, re.DOTALL) == [f"<h1>{heading}</h1>"]
    # Board shows the first-run panel instead while no repo is registered: see test_repos.py.
    not_built = "<p>This screen is not built yet.</p>" in page.split("</header>")[1]
    assert not_built == (path == "/metrics")


def test_the_name_is_escaped_on_every_screen() -> None:
    with new_client('<img src=x>"&') as client:
        sign_in(client)
        for path in SCREENS:
            page = client.get(path).text
            assert "<strong>&lt;img src=x&gt;&#34;&amp;</strong>" in page
            assert "<img" not in page


def test_sign_in_has_no_header() -> None:
    with new_client() as client:
        page = client.get("/sign-in").text
    assert "<header" not in page and "<nav" not in page and "Skip to content" not in page
    assert '<main class="sign-in">' in page
    assert "<title>Crewboard: Sign in</title>" in page


# AC-3. What the script does was checked in a browser; these check how it is loaded.


@pytest.mark.parametrize("path", ["/sign-in?wrong", *SCREENS])
def test_the_theme_is_set_before_the_page_is_drawn(client: TestClient, path: str) -> None:
    head = client.get(path).text.split("</head>")[0]
    scripts = [attrs for tag, attrs, _ in Outline(head).found if tag == "script"]
    assert scripts[0] == {"src": "/static/theme.js"}  # neither deferred nor async
    assert client.get("/static/theme.js").status_code == 200


# AC-2, AC-4


def test_color_tokens_match_the_design() -> None:
    for ours, theirs in [(":root", ".cb"), (":root[data-theme=dark]", ":root[data-theme=dark]")]:
        tokens = {name: value for name, value in THEIRS[theirs].items() if name[:2] == "--"}
        assert len(tokens) == 23
        assert OURS[ours] == tokens


def test_components_match_the_design() -> None:
    # Links as buttons need no rule of their own here, because no other rule outranks .btn.
    covered = {".cb", ":root[data-theme=dark]", "a.btn", "a.btn.primary"}
    # The usage meter waits for usage data (G17), and the prototype's controls are not built.
    covered |= {".meter", ".meter i", 'aside[aria-label="Prototype controls"]'}
    assert len(THEIRS) > 40
    for selector, declarations in THEIRS.items():
        if selector not in covered:
            assert declarations.items() <= OURS[selector].items(), selector
    assert OURS["body"].items() >= {
        "background": "var(--bg)",
        "color": "var(--ink)",
        "font": '13px/1.45 "IBM Plex Sans",system-ui,sans-serif',
    }.items()
    assert OURS["h1"].items() >= {"font-size": "20px", "font-weight": "600"}.items()
    assert OURS[".reading"] == {"font-size": "14px"}
    assert OURS[".col-head"] == {"font-size": "12px", "font-weight": "700"}
    assert OURS[".btn.destructive"] == {"border-color": "var(--bad)", "color": "var(--bad)"}
    # Equal weight, so the later rule wins: a disabled button must look disabled.
    assert CSS.index(".btn:disabled{") > CSS.index(".btn.destructive{") > CSS.index(".btn.primary{")
    # Only the design's shadows: its three, and the glow of the dot on the current screen.
    shadows = set(re.findall(r"box-shadow:([^;}]+)", CSS))
    assert shadows == {"var(--raise)", "var(--lift)", "var(--press)", "none", "0 0 6px rgba(226,114,58,.7)"}


def test_each_status_has_its_own_shape_and_colors() -> None:
    names = ["need", "work", "ok", "bad", "idle"]
    shapes = [OURS.get(f".chip.{name}::before") or OURS[f".{name}::before"] for name in names]
    colors = [OURS[f".{name}"] for name in names]
    assert len({str(shape) for shape in shapes}) == len({str(pair) for pair in colors}) == 5


# AC-5


def test_fonts_are_served(client: TestClient) -> None:
    faces = re.findall(r'@font-face\{font-family:"([^"]+)";font-weight:(\d+);.*?/(\w+-\w+)\.woff2', CSS)
    assert faces == FONTS
    client.cookies.clear()
    for *_, file in FONTS:
        response = client.get(f"/static/fonts/{file}.woff2")
        assert response.status_code == 200
        assert response.content[:4] == b"wOF2"
    licence = (ROOT / "app/static/fonts/LICENSE.md").read_text()
    assert "SIL OPEN FONT LICENSE Version 1.1" in licence


def test_the_stylesheet_uses_local_files_only() -> None:
    urls = re.findall(r'url\("?([^")]+)', CSS)
    assert urls == [f"fonts/{file}.woff2" for *_, file in FONTS]
    assert "@import" not in CSS and "//" not in CSS
    for selector, declarations in OURS.items():
        font = declarations.get("font", "") + declarations.get("font-family", "")
        assert font in ("", "inherit") or "IBM Plex" in font, selector


# AC-6


def test_skip_to_content(client: TestClient) -> None:
    page = client.get("/").text
    stops = [
        (tag, attrs.get("href"))
        for tag, attrs, _ in Outline(page.split("<body>")[1]).found
        if tag in ("a", "button", "input", "select", "textarea") or "tabindex" in attrs
    ]
    assert stops[0] == ("a", "#main")
    assert '<main id="main" tabindex="-1">' in page.split("</header>")[1]
    # Off screen only while it does not have the focus.
    assert [selector for selector in OURS if ".skip" in selector] == [".skip:not(:focus)"]
    assert OURS[":focus-visible"]["outline"] == "2px solid var(--ac)"
