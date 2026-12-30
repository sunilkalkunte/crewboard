"""Crewboard's pages."""

from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from app.access import SIGN_IN, Access, Guard, same

HERE = Path(__file__).parent
templates = Jinja2Templates(HERE / "templates")
SCREENS = {
    "/": "Board",
    "/inbox": "Inbox",
    "/audit": "Audit",
    "/metrics": "Metrics",
    "/projects": "Projects",
}


def create_app(port: int, token: str, person: str) -> Guard:
    access = Access(port, token)
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        dependencies=[Depends(access.check_csrf)],
    )
    app.mount("/static", StaticFiles(directory=HERE / "static"))

    @app.exception_handler(HTTPException)
    async def refused(request: Request, error: HTTPException) -> Response:
        return PlainTextResponse(error.detail, error.status_code, error.headers)

    async def not_built(request: Request) -> Response:
        context = {
            "screens": SCREENS,
            "screen": SCREENS[request.scope["path"]],
            "person": person,
            "csrf": access.session_csrf(request),
        }
        return templates.TemplateResponse(request, "not_built.html", context)

    for path in SCREENS:
        app.get(path)(not_built)

    @app.get(SIGN_IN)
    async def sign_in_page(request: Request) -> Response:
        if "wrong" in request.query_params:
            state = "wrong"
        elif access.session_csrf(request):
            return RedirectResponse("/", 303)
        elif access.cookie in request.cookies:
            state = "ended"
        else:
            state = "out" if "signed-out" in request.query_params else "empty"
        context = {"state": state, "csrf": access.sign_in_csrf}
        return templates.TemplateResponse(request, "sign_in.html", context)

    @app.post(SIGN_IN)
    async def sign_in(request: Request) -> Response:
        form = await request.form()
        if not same(form.get("token"), access.token):
            return RedirectResponse(f"{SIGN_IN}?wrong", 303)
        response = RedirectResponse("/", 303)
        access.start_session(request, response)
        return response

    @app.post("/sign-out")
    async def sign_out(request: Request) -> Response:
        access.end_session(request)
        response = RedirectResponse(f"{SIGN_IN}?signed-out", 303)
        response.delete_cookie(access.cookie, httponly=True, samesite="strict")
        return response

    return Guard(app, access)
