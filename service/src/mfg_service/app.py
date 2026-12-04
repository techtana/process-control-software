"""The web application: sign-in, sessions, request checks, errors.

Identity: a browser signs in through OIDC (or, on a developer's own machine,
dev mode) and gets a signed session cookie; an API client sends a bearer
token. Either way the result is a user ID that must belong to an active suite
account. What that account may do is checked again by the runtime on every
action.

Requests that change anything and come from a browser session must carry
the session's CSRF token (form field ``csrf`` or header ``X-CSRF-Token``).
Bearer-token requests are exempt, since a browser never sends those on its
own.
"""

from __future__ import annotations

import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

import httpx2
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from mfg_access import AccessError
from mfg_change import ChangeError
from mfg_collection import CollectionError
from mfg_contracts import ContractError
from mfg_facility import FacilityError
from mfg_fdc import FdcError
from mfg_maintenance import TicketError
from mfg_recipe import RecipeError
from mfg_runtime import HoldError, SiteError
from mfg_spc import SpcError
from r2r_control.online import OnlineControlError

from .config import ServiceConfig
from .oidc import OidcClient, SignInError
from .runner import Runner

log = logging.getLogger("mfg_service")
HERE = Path(__file__).parent

RULE_ERRORS = (SiteError, RecipeError, ChangeError, SpcError, HoldError, FdcError, TicketError,
               ContractError, OnlineControlError, CollectionError, FacilityError)


class NotSignedIn(Exception):
    pass


class CsrfError(Exception):
    pass


def create_app(config: ServiceConfig, runner: Runner, *,
               oidc_http: httpx2.Client | None = None, run_loop: bool = True) -> FastAPI:
    problems = config.check()
    if problems:
        raise ValueError("configuration problems:\n- " + "\n- ".join(problems))
    oidc = OidcClient(config.auth, oidc_http) if config.auth.mode == "oidc" else None

    @asynccontextmanager
    async def lifespan(app):
        if run_loop:
            runner.start()
        try:
            yield
        finally:
            runner.stop()

    app = FastAPI(title="Production system site service", version="0.1.0",
                  docs_url="/api/v1/docs", openapi_url="/api/v1/openapi.json",
                  redoc_url=None, lifespan=lifespan)
    app.add_middleware(SessionMiddleware, secret_key=config.session_secret,
                       session_cookie="mfg_session",
                       max_age=int(config.session_hours * 3600),
                       same_site="lax", https_only=config.secure_cookies)
    app.state.config = config
    app.state.runner = runner
    app.state.oidc = oidc
    app.state.templates = Jinja2Templates(directory=str(HERE / "templates"))
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    # ----- identity -----

    def user_id(request: Request) -> str:
        """The signed-in user, after checking their account is active."""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            if oidc is None:
                raise NotSignedIn("bearer tokens are not accepted in dev mode")
            uid = oidc.verify_bearer(header[7:].strip())
            via_session = False
        else:
            s = request.session
            uid = s.get("user")
            if not uid or time.time() - s.get("since", 0) > config.session_hours * 3600:
                request.session.clear()
                raise NotSignedIn("not signed in")
            via_session = True
        if via_session and request.method not in ("GET", "HEAD", "OPTIONS"):
            sent = request.headers.get("x-csrf-token") or getattr(request.state, "form_csrf", None)
            if not sent or not secrets.compare_digest(sent, request.session.get("csrf", "")):
                raise CsrfError("missing or wrong CSRF token")
        with runner.locked() as site:
            acct = site.access.user(uid)
            if acct is None or not acct.active:
                reason = "has no account" if acct is None else "is deactivated"
                site.access.deny(uid, "sign_in", request.url.path, f"{uid!r} {reason}")
                request.session.clear()
                raise AccessError(f"{uid!r} {reason}")
        return uid

    app.state.user_id = user_id

    def start_session(request: Request, uid: str) -> None:
        request.session.clear()
        request.session.update(user=uid, since=time.time(), csrf=secrets.token_urlsafe(32))

    # ----- sign-in routes -----

    @app.get("/login", include_in_schema=False)
    def login(request: Request):
        if oidc is None:
            return RedirectResponse("/dev-login", 303)
        try:
            return RedirectResponse(oidc.start(request.session), 303)
        except SignInError as exc:
            return _page(request, "message.html", 503, title="Sign-in unavailable",
                         message=str(exc))

    @app.get("/auth/callback", include_in_schema=False)
    def callback(request: Request):
        if oidc is None:
            return RedirectResponse("/", 303)
        try:
            uid = oidc.finish(request.session, dict(request.query_params))
        except SignInError as exc:
            return _page(request, "message.html", 401, title="Sign-in failed", message=str(exc))
        with runner.locked() as site:
            acct = site.access.user(uid)
            if acct is None or not acct.active:
                reason = "has no account" if acct is None else "is deactivated"
                site.access.deny(uid, "sign_in", "/auth/callback", f"{uid!r} {reason}")
                return _page(request, "message.html", 403, title="No access",
                             message=f"You signed in as {uid}, but that user {reason} on "
                                     "this site. Ask an administrator.")
        start_session(request, uid)
        return RedirectResponse("/", 303)

    @app.get("/dev-login", include_in_schema=False)
    def dev_login_page(request: Request):
        if oidc is not None:
            return RedirectResponse("/login", 303)
        with runner.locked() as site:
            users = [u for u in site.access.users() if u.active]
        return _page(request, "dev_login.html", 200, users=users)

    @app.post("/dev-login", include_in_schema=False)
    async def dev_login(request: Request):
        if oidc is not None:
            return RedirectResponse("/login", 303)
        form = await request.form()
        uid = str(form.get("user_id", ""))
        with runner.locked() as site:
            acct = site.access.user(uid)
            ok = acct is not None and acct.active
        if not ok:
            return RedirectResponse("/dev-login", 303)
        start_session(request, uid)
        return RedirectResponse("/", 303)

    @app.post("/logout", include_in_schema=False)
    async def logout(request: Request):
        form = await request.form()
        if not secrets.compare_digest(str(form.get("csrf", "")),
                                      request.session.get("csrf", "") or "-"):
            return RedirectResponse("/", 303)
        request.session.clear()
        if oidc is not None:
            try:
                url = oidc.logout_url(str(request.base_url))
            except SignInError:
                url = None
            if url:
                return RedirectResponse(url, 303)
        return _page(request, "message.html", 200, title="Signed out",
                     message="You are signed out.")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        h = runner.health
        stale = (h.last_tick is None and run_loop) or (
            h.last_tick is not None
            and (runner.clock() - h.last_tick).total_seconds() > 5 * config.tick_seconds + 60)
        ok = (runner.alive or not run_loop) and not stale
        return JSONResponse({"ok": ok, "loop_alive": runner.alive,
                             "last_tick": h.last_tick.isoformat() if h.last_tick else None,
                             "errors": h.errors}, status_code=200 if ok else 503)

    # ----- errors -----

    def wants_html(request: Request) -> bool:
        return not request.url.path.startswith("/api/")

    @app.exception_handler(NotSignedIn)
    async def _not_signed_in(request: Request, exc: NotSignedIn):
        if wants_html(request):
            return RedirectResponse("/login", 303)
        return JSONResponse({"error": "not_signed_in", "detail": str(exc)}, 401)

    @app.exception_handler(SignInError)
    async def _bad_token(request: Request, exc: SignInError):
        return JSONResponse({"error": "invalid_token", "detail": str(exc)}, 401,
                            headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(CsrfError)
    async def _csrf(request: Request, exc: CsrfError):
        return JSONResponse({"error": "csrf", "detail": str(exc)}, 403)

    @app.exception_handler(AccessError)
    async def _access(request: Request, exc: AccessError):
        return _error(request, 403, "forbidden", str(exc))

    for error_type in RULE_ERRORS:
        @app.exception_handler(error_type)
        async def _rule(request: Request, exc: Exception):
            msg = str(exc)
            status = 404 if msg.startswith(("no ", "unknown ")) else 409
            return _error(request, status, "rejected", msg)

    def _error(request: Request, status: int, code: str, msg: str):
        if wants_html(request):
            request.session["flash"] = ("error", msg)
            back = request.headers.get("referer") or "/"
            return RedirectResponse(back, 303)
        return JSONResponse({"error": code, "detail": msg}, status)

    def _page(request: Request, name: str, status: int, **ctx):
        return app.state.templates.TemplateResponse(
            request, name, {"config": config, "me": None, **ctx}, status_code=status)

    from .api import router as api_router
    from .api_ops import router as ops_router
    from .web import router as web_router
    app.include_router(api_router)
    app.include_router(ops_router)
    app.include_router(web_router)
    return app


def build(config: ServiceConfig, *, clock: Callable | None = None,
          oidc_http: httpx2.Client | None = None, run_loop: bool = True) -> FastAPI:
    """Open the site from the configuration and return the app."""
    from .runner import open_site
    kwargs = {} if clock is None else {"clock": clock}
    site = open_site(config, **kwargs)
    runner = Runner(site, config, **kwargs)
    try:
        return create_app(config, runner, oidc_http=oidc_http, run_loop=run_loop)
    except Exception:
        runner.close()
        raise
