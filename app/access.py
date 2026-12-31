"""Who may use Crewboard: host and origin checks, sessions and cross-site tokens."""

import secrets

from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SIGN_IN = "/sign-in"
STATIC = "/static/"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
STALE = "This page is out of date. Go back, reload the page and try again."
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)


def same(given: object, expected: str) -> bool:
    """Compare in constant time. Bytes, because compare_digest rejects non-ASCII text."""
    if not isinstance(given, str):
        return False
    return secrets.compare_digest(given.encode(errors="replace"), expected.encode())


class Access:
    """The access token and sessions. In memory only, so a restart ends every session."""

    def __init__(self, port: int, token: str) -> None:
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        self.hosts = hosts
        self.origins = tuple(f"http://{host}" for host in hosts)
        # Browsers share cookies between ports, so the port keeps two Crewboards apart.
        self.cookie = f"crewboard_session_{port}"
        self.token = token
        self.sign_in_csrf = secrets.token_urlsafe(32)
        self.sessions: dict[str, str] = {}  # session id -> its cross-site token

    def session_csrf(self, request: Request) -> str | None:
        return self.sessions.get(request.cookies.get(self.cookie, ""))

    def start_session(self, request: Request, response: Response) -> None:
        self.end_session(request)
        session = secrets.token_urlsafe(32)
        self.sessions[session] = secrets.token_urlsafe(32)
        response.set_cookie(self.cookie, session, httponly=True, samesite="strict")

    def end_session(self, request: Request) -> None:
        self.sessions.pop(request.cookies.get(self.cookie, ""), None)

    def refusal(self, request: Request) -> Response | None:
        """The response for a request that must not reach the app, or None."""
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or hosts[0] not in self.hosts:
            return PlainTextResponse("Crewboard does not answer to this address.", 400)
        safe = request.method in SAFE_METHODS
        origins = request.headers.getlist("origin")
        if not safe and any(origin not in self.origins for origin in origins):
            return PlainTextResponse("Crewboard refuses requests from other sites.", 403)
        path = request.scope["path"]
        if path == SIGN_IN or path.startswith(STATIC) or self.session_csrf(request):
            return None
        # The cookie is kept, so that the sign-in page can say that the session ended.
        return RedirectResponse(SIGN_IN, 303) if safe else PlainTextResponse(STALE, 401)

    async def check_csrf(self, request: Request) -> None:
        """Runs before every route, so that no action can be added without it."""
        if request.method in SAFE_METHODS:
            return
        signing_in = request.scope["path"] == SIGN_IN
        expected = self.sign_in_csrf if signing_in else self.session_csrf(request)
        # No files, because a large one would be written to disk. The forms here are small.
        form = await request.form(max_files=0, max_fields=4, max_part_size=4096)
        if expected is None or not same(form.get("csrf"), expected):
            raise HTTPException(403, STALE)


class Guard:
    """Wraps the whole app, so that error pages are covered too."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self.app = app
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CSP
                headers["X-Content-Type-Options"] = "nosniff"
                # Not no-referrer, which makes browsers send "Origin: null" with a form.
                headers["Referrer-Policy"] = "same-origin"
                if not scope["path"].startswith(STATIC):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        response = self.access.refusal(Request(scope)) or self.app
        await response(scope, receive, send_with_headers)
