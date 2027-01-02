"""Crewboard's pages."""

from collections.abc import Callable
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.access import SIGN_IN, Access, Guard, same
from app.audit import audit, export
from app.detail import detail
from app.live import Live
from app.metrics import RANGES, metrics
from app.reader import check
from app.spec import view
from app.store import Refused, Repo, Store
from app.views import board

HERE = Path(__file__).parent
templates = Jinja2Templates(HERE / "templates")
SCREENS = {
    "/": "Board",
    "/inbox": "Inbox",
    "/audit": "Audit",
    "/metrics": "Metrics",
    "/projects": "Projects",
}
BOARD = "/"
INBOX = "/inbox"
AUDIT = "/audit"
METRICS = "/metrics"
PROJECTS = "/projects"
NOT_EXPORTED = (
    "Nothing was exported, because a filter was not recognised. "
    "Open Audit and choose the filters again."
)


def create_app(
    port: int,
    token: str,
    person: str,
    store: Store,
    stopping: Callable[[], bool] = lambda: False,
) -> Guard:
    access = Access(port, token)
    updates = Live(store)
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

    async def page(
        request: Request, template: str, path: str, status: int = 200, **context: object
    ) -> Response:
        repos = store.repos()
        context |= {
            "registered": repos,
            "screens": SCREENS,
            "screen": SCREENS[path],
            "person": person,
            "csrf": access.session_csrf(request),
        }

        def shown() -> Response:
            # Every page reads the tasks, for the badge in its header.
            context["board"] = board(repos)
            return templates.TemplateResponse(request, template, context, status)

        # In another thread, because it reads files, and because a task or a spec can be long.
        return await run_in_threadpool(shown)

    @app.get(BOARD)
    async def board_page(request: Request) -> Response:
        return await page(request, "board.html", BOARD)

    @app.get(INBOX)
    async def inbox_page(request: Request) -> Response:
        return await page(request, "inbox.html", INBOX)

    @app.get(f"{INBOX}/count")
    async def inbox_count() -> Response:
        """What an open page needs to update its badge."""
        found = await run_in_threadpool(board, store.repos())
        return JSONResponse({"count": len(found.escalated), "label": found.inbox_label})

    @app.get(AUDIT)
    async def audit_page(request: Request) -> Response:
        found = await run_in_threadpool(
            audit, store.repos(), store.actions(), request.query_params
        )
        return await page(request, "audit.html", AUDIT, audit=found)

    @app.get(f"{AUDIT}/export")
    async def audit_export(request: Request) -> Response:
        found = await run_in_threadpool(
            export, store.repos(), store.actions(), request.query_params
        )
        if found is None:
            raise HTTPException(400, NOT_EXPORTED)
        headers = {"Content-Disposition": 'attachment; filename="crewboard-audit.csv"'}
        return Response(found, media_type="text/csv", headers=headers)

    @app.get(METRICS)
    async def metrics_page(request: Request) -> Response:
        found = await run_in_threadpool(metrics, store.repos(), request.query_params)
        return await page(request, "metrics.html", METRICS, metrics=found, ranges=RANGES)

    @app.get("/live")
    async def live(request: Request) -> Response:
        def alive() -> bool:
            return bool(access.session_csrf(request)) and not stopping()

        return StreamingResponse(updates.events(alive), media_type="text/event-stream")

    @app.get("/repos/{repo_id}/tasks/{task_id}")
    async def task_page(request: Request, repo_id: str, task_id: str) -> Response:
        found = await run_in_threadpool(detail, find(repo_id), task_id)
        if not found:
            raise HTTPException(404)
        return await page(request, "task.html", BOARD, task=found)

    @app.get("/repos/{repo_id}/tasks/{task_id}/spec")
    async def spec_page(request: Request, repo_id: str, task_id: str) -> Response:
        found = await run_in_threadpool(view, find(repo_id), task_id)
        if not found:
            raise HTTPException(404)
        return await page(request, "spec.html", BOARD, spec=found)

    @app.get(PROJECTS)
    async def projects(request: Request) -> Response:
        # In another thread, so that a repo with large files does not hold up the other pages.
        repos = [(repo, await run_in_threadpool(check, repo.path)) for repo in store.repos()]
        return await page(request, "projects.html", PROJECTS, repos=repos)

    @app.get(f"{PROJECTS}/add")
    async def add_page(request: Request) -> Response:
        return await page(request, "add_repo.html", PROJECTS)

    @app.post(f"{PROJECTS}/add")
    async def add(request: Request) -> Response:
        # Not a Form parameter: FastAPI would read it before check_csrf applies its limits.
        typed = str((await request.form()).get("path", ""))
        try:
            store.add(typed, person)
        except Refused as error:
            return await page(
                request, "add_repo.html", PROJECTS, 422, typed=typed, error=str(error)
            )
        return RedirectResponse(PROJECTS, 303)

    def find(repo_id: str) -> Repo:
        # Compared as text, so that no id is too large for a number.
        for repo in store.repos():
            if str(repo.id) == repo_id:
                return repo
        raise HTTPException(404)

    @app.get(f"{PROJECTS}/{{repo_id}}/remove")
    async def remove_page(request: Request, repo_id: str) -> Response:
        return await page(request, "remove_repo.html", PROJECTS, repo=find(repo_id))

    @app.post(f"{PROJECTS}/{{repo_id}}/remove")
    async def remove(repo_id: str) -> Response:
        if not store.remove(find(repo_id), person):
            raise HTTPException(404)
        return RedirectResponse(PROJECTS, 303)

    @app.get(SIGN_IN)
    async def sign_in_page(request: Request) -> Response:
        if "wrong" in request.query_params:
            state = "wrong"
        elif access.session_csrf(request):
            return RedirectResponse("/", 303)
        elif access.cookie in request.cookies or "ended" in request.query_params:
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
