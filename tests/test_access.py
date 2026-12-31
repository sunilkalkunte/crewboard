import logging
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.store import Store, data_folder
from app.web import SCREENS, create_app

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = "the-real-access-token"
COOKIE = f"crewboard_session_{PORT}"
FIRST_RUN = (
    "Board Add your first repository Crewboard runs on your machine and works on a branch. It "
    "works through swfactory, which runs the agents and controls merging. Choose a local Git "
    "repository with swfactory set up Check its test command in factory.config.json Set the "
    "protected paths in factory.config.json Choose a repository"
)
STALE = "Go back, reload the page and try again."


def new_client(person: str = "Dana Okafor", base: str = BASE) -> TestClient:
    # The folder is a temporary one, set in conftest.py.
    app = create_app(PORT, TOKEN, person, Store(data_folder()))
    return TestClient(app, base_url=base, follow_redirects=False, raise_server_exceptions=False)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with new_client() as client:
        yield client


def csrf(client: TestClient, path: str = "/sign-in") -> str:
    found = re.search(r'name="csrf" value="([^"]+)"', client.get(path).text)
    assert found
    return found[1]


def sign_in(client: TestClient, token: str = TOKEN, **headers: str):
    data = {"csrf": csrf(client, "/sign-in?wrong"), "token": token}
    return client.post("/sign-in", data=data, headers=headers)


def signed_in(client: TestClient) -> bool:
    return client.get("/").status_code == 200


# AC-2


@pytest.mark.parametrize("path", ["/", "/sign-in", "/static/crewboard.css", "/nothing"])
@pytest.mark.parametrize(
    "host",
    ["evil.example", "127.0.0.1", "localhost", "localhost:1", "127.0.0.1:87650", "", "[::1]:8765"],
)
def test_other_hosts_are_refused(client: TestClient, path: str, host: str) -> None:
    response = client.get(path, headers={"Host": host})
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")


def test_a_second_host_header_is_refused(client: TestClient) -> None:
    headers = [("Host", f"127.0.0.1:{PORT}"), ("Host", "evil.example")]
    assert client.get("/sign-in", headers=headers).status_code == 400


def test_sign_in_with_another_host_is_refused(client: TestClient) -> None:
    assert sign_in(client, Host="evil.example").status_code == 400
    assert not signed_in(client)


def test_localhost_is_accepted() -> None:
    with new_client(base=f"http://localhost:{PORT}") as client:
        sign_in(client, Origin=f"http://localhost:{PORT}")
        assert signed_in(client)


# AC-3, AC-12


@pytest.mark.parametrize(
    "path",
    [
        *SCREENS, "/projects/add", "/projects/1/remove", "/docs", "/redoc", "/openapi.json", "/nothing", "/sign-in/", "/static",
        "//static/x",
    ],
)
def test_pages_need_a_session(client: TestClient, path: str) -> None:
    response = client.get(BASE + path)
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in"
    assert response.text == ""
    assert client.post(BASE + path).status_code == 401


def test_static_files_need_no_session(client: TestClient) -> None:
    assert client.get("/static/crewboard.css").status_code == 200
    assert client.get("/static/crewboard.js").status_code == 200
    assert client.get("/static/%2e%2e/web.py").status_code == 404


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/nothing"])
def test_there_are_no_api_docs(client: TestClient, path: str) -> None:
    sign_in(client)
    assert client.get(path).status_code == 404


def test_signed_in_pages() -> None:
    with new_client("<b>Dana</b>") as client:
        response = sign_in(client)
        assert (response.status_code, response.headers["location"]) == (303, "/")
        page = client.get("/").text
        assert "&lt;b&gt;Dana&lt;/b&gt;" in page and "<b>" not in page
        main = page.split('<main id="main" tabindex="-1">')[1].split("</main>")[0]
        assert " ".join(re.sub(r"<[^>]*>", "", main).split()) == FIRST_RUN
        assert client.get("/sign-in").headers["location"] == "/"


# AC-5


def test_the_token_is_only_read_from_the_body(client: TestClient) -> None:
    data = {"csrf": csrf(client)}
    response = client.post("/sign-in", params={"token": TOKEN}, data=data)
    assert response.headers["location"] == "/sign-in?wrong"
    client.get("/sign-in", params={"token": TOKEN})
    client.get("/", headers={"Authorization": f"Bearer {TOKEN}"})
    assert not signed_in(client)


def test_the_token_is_never_sent_back_or_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, "app")
    caplog.set_level(logging.DEBUG, "uvicorn")
    form = {"token": TOKEN}
    responses = [
        client.post("/sign-in", data=form),
        client.post("/sign-in", json=form),
        client.post("/sign-in", files={"token": TOKEN}),
        sign_in(client, TOKEN + "x"),
        client.get("/sign-in?wrong"),
        sign_in(client),
        client.get("/"),
    ]
    assert [r.status_code for r in responses] == [403, 403, 400, 303, 200, 303, 200]
    for response in responses:
        assert TOKEN not in response.text + str(response.headers)
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("token", ["", "x", TOKEN + "x", TOKEN[:-1], "tökén", "\0"])
def test_wrong_tokens_are_refused(client: TestClient, token: str) -> None:
    assert sign_in(client, token).headers["location"] == "/sign-in?wrong"
    assert not signed_in(client)


# AC-6, AC-8


def test_session_cookie(client: TestClient) -> None:
    cookie = sign_in(client).headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie


def test_a_restart_ends_sessions(client: TestClient) -> None:
    sign_in(client)
    with new_client() as restarted:
        restarted.cookies.set(COOKIE, client.cookies[COOKIE])
        assert not signed_in(restarted)


def test_sign_out_ends_the_session_on_the_server(client: TestClient) -> None:
    sign_in(client)
    old = client.cookies[COOKIE]
    client.post("/sign-out", data={"csrf": csrf(client, "/")})
    assert COOKIE not in client.cookies
    client.cookies.set(COOKIE, old)
    assert not signed_in(client)


def test_signing_in_again_ends_the_earlier_session(client: TestClient) -> None:
    sign_in(client)
    old = client.cookies[COOKIE]
    sign_in(client)
    assert client.cookies[COOKIE] != old
    client.cookies.clear()
    client.cookies.set(COOKIE, old)
    assert not signed_in(client)


# AC-7

CHIPS = ["Wrong token", "Session ended", "Signed out"]


def shown(page: str) -> list[str]:
    return [chip for chip in CHIPS if chip in page]


def test_empty_state(client: TestClient) -> None:
    page = client.get("/sign-in").text
    assert shown(page) == []
    assert 'type="password" autocomplete="off" aria-invalid="false"' in page
    assert 'aria-describedby="hint">' in page
    assert "autofocus" not in page
    # Enabled, so that sign-in works without the script, which disables it while empty.
    button = re.search(r"<button[^>]*>Sign in</button>", page)
    assert button and "disabled" not in button[0]
    assert "Find the token in the terminal where you started Crewboard." in page


def test_session_ended_state(client: TestClient) -> None:
    client.cookies.set(COOKIE, "unknown")
    assert client.get("/").headers["location"] == "/sign-in"
    page = client.get("/sign-in").text
    assert shown(page) == ["Session ended"]
    assert re.search(r'<p role="status".*Sign in again to continue\.', page)


@pytest.mark.parametrize("cookie", [None, "unknown", "valid"])
def test_wrong_token_state(client: TestClient, cookie: str | None) -> None:
    if cookie == "valid":
        sign_in(client)
    elif cookie:
        client.cookies.set(COOKIE, cookie)
    page = client.get(sign_in(client, "typed-text").headers["location"]).text
    assert shown(page) == ["Wrong token"]
    assert re.search(r'<p role="alert".*Copy it again and retry\.', page)
    assert 'aria-invalid="true" aria-describedby="wrong hint" autofocus>' in page
    assert '<p role="alert" id="wrong"' in page
    assert "typed-text" not in page


def test_signed_out_state(client: TestClient) -> None:
    sign_in(client)
    response = client.post("/sign-out", data={"csrf": csrf(client, "/")})
    page = client.get(response.headers["location"]).text
    assert shown(page) == ["Signed out"]
    assert re.search(r'<p role="status".*You have signed out\.', page)
    assert shown(client.get("/sign-in").text) == []


# AC-9, AC-13

FOREIGN = [
    "null", "", "http://evil.example", f"https://127.0.0.1:{PORT}", "http://localhost:1",
    "http://localhost", f"http://localhost:{PORT}.evil.example",
]  # fmt: skip


@pytest.mark.parametrize("origin", FOREIGN)
def test_foreign_origins_are_refused(client: TestClient, origin: str) -> None:
    response = sign_in(client, Origin=origin)
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/plain")
    assert not signed_in(client)

    sign_in(client)
    data = {"csrf": csrf(client, "/")}
    assert client.post("/sign-out", data=data, headers={"Origin": origin}).status_code == 403
    assert signed_in(client)


@pytest.mark.parametrize("token", [None, "", "wrong", "tökén"])
def test_a_cross_site_token_is_needed(client: TestClient, token: str | None) -> None:
    data = {} if token is None else {"csrf": token}
    response = client.post("/sign-in", data=data | {"token": TOKEN}, headers={"Origin": BASE})
    assert response.status_code == 403
    assert STALE in response.text
    assert not signed_in(client)

    sign_in(client)
    assert client.post("/sign-out", data=data).status_code == 403
    assert signed_in(client)


@pytest.mark.parametrize("multipart", [False, True])
@pytest.mark.parametrize(
    "extra", [{"extra": "x" * 5000}, {f"extra{n}": "x" for n in range(5)}], ids=["size", "count"]
)
def test_oversized_requests_are_refused(
    client: TestClient, extra: dict[str, str], multipart: bool
) -> None:
    def post(path: str, data: dict[str, str]) -> int:
        if multipart:
            parts = {name: (None, value) for name, value in data.items()}
            return client.post(path, files=parts).status_code
        return client.post(path, data=data).status_code

    data = {"csrf": csrf(client), "token": TOKEN}
    assert post("/sign-in", data | extra) == 400
    assert not signed_in(client)

    assert post("/sign-in", data) == 303
    assert signed_in(client)
    assert post("/sign-out", {"csrf": csrf(client, "/")} | extra) == 400
    assert signed_in(client)


def test_cross_site_tokens_belong_to_one_session(client: TestClient) -> None:
    before = csrf(client)
    sign_in(client)
    first = csrf(client, "/")
    client.cookies.clear()
    sign_in(client)
    for token in (before, first):
        assert client.post("/sign-out", data={"csrf": token}).status_code == 403
    assert signed_in(client)


def test_a_sign_in_form_left_open_across_a_restart(client: TestClient) -> None:
    old = csrf(client)
    with new_client() as restarted:
        response = restarted.post("/sign-in", data={"csrf": old, "token": TOKEN})
        assert response.status_code == 403
        assert STALE in response.text
        sign_in(restarted)
        assert signed_in(restarted)


def test_sign_out_without_a_session(client: TestClient) -> None:
    sign_in(client)
    data = {"csrf": csrf(client, "/")}
    with new_client() as restarted:
        restarted.cookies.set(COOKIE, client.cookies[COOKIE])
        response = restarted.post("/sign-out", data=data)
        assert response.status_code == 401
        assert STALE in response.text
        assert "set-cookie" not in response.headers
        assert restarted.get("/").headers["location"] == "/sign-in"
        assert shown(restarted.get("/sign-in").text) == ["Session ended"]


# AC-10, AC-16


def test_every_response_has_the_policy(client: TestClient) -> None:
    async def fail() -> None:
        raise RuntimeError

    client.app.app.add_api_route("/fail", fail)  # type: ignore[attr-defined]
    pages = [
        client.get("/sign-in", headers={"Host": "evil.example"}),
        client.get("/"),
        client.post("/nothing"),
        client.post("/sign-in"),
        client.get("/sign-in"),
        client.head("/sign-in"),
        sign_in(client),
        client.get("/"),
        client.get("/nothing"),
        client.get("/fail"),
    ]
    files = [client.get("/static/crewboard.js"), client.get("/static/nothing")]
    codes = [response.status_code for response in pages + files]
    assert codes == [400, 303, 401, 403, 200, 200, 303, 200, 404, 500, 200, 404]
    for response in pages + files:
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "same-origin"
        policy = dict(
            part.split(" ", 1) for part in response.headers["content-security-policy"].split("; ")
        )
        assert policy == {
            "default-src": "'none'",
            "script-src": "'self'",
            "style-src": "'self'",
            "img-src": "'self'",
            "font-src": "'self'",
            "connect-src": "'self'",
            "form-action": "'self'",
            "base-uri": "'none'",
            "frame-ancestors": "'none'",
        }
    for response in pages:
        assert response.headers["cache-control"] == "no-store"


def test_pages_have_nothing_inline_and_no_other_host(client: TestClient) -> None:
    pages = [client.get("/sign-in").text, client.get("/sign-in?wrong").text]
    sign_in(client)
    pages.extend(client.get(path).text for path in [*SCREENS, "/projects/add"])
    for page in pages:
        assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?! src=)|https?://", page)
