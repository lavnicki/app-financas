"""App FastAPI (ADR-01, ADR-08). Rotas de tela ficam em `finapp.web.routes`, uma por módulo."""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from finapp.db import DatabaseError, close_pool, init_pool, system_session
from finapp.web import routes
from finapp.web.csrf import csrf_middleware
from finapp.web.deps import WEB_DIR, app_settings, current_user

logger = logging.getLogger(__name__)
READY_TIMEOUT = 2.0  # s: com o banco fora, o 503 não espera os 30 s do pool
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; base-uri 'self'; frame-ancestors 'none'"
    ),  # `data:` é dos ícones do Pico.css (seta do select, marca do checkbox); sem `unsafe-*`
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def _csp_conexoes(nonce: str) -> str:
    """Política de `/conexoes`: iframe e API da Pluggy e `<style>` com nonce."""
    return (
        f"{SECURITY_HEADERS['Content-Security-Policy']}; frame-src https://connect.pluggy.ai;"
        f" connect-src 'self' https://api.pluggy.ai; style-src 'self' 'nonce-{nonce}'"
    )


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_pool(app_settings().db_url)
    yield
    close_pool()


async def _security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    try:
        response = await call_next(request)
    except Exception as exc:  # senão o 500 sairia do ServerErrorMiddleware, sem cabeçalhos
        logger.error("erro não tratado: %s", type(exc).__name__)
        response = PlainTextResponse("Erro interno", status_code=500)
    response.headers.update(SECURITY_HEADERS)
    if request.url.path.startswith("/static/"):  # sem isto, a tela nova sai com o CSS antigo
        response.headers["Cache-Control"] = "no-cache"  # guarda, mas confere o ETag a cada uso
    if nonce := getattr(request.state, "csp_nonce", None):  # só a página do Pluggy Connect
        response.headers["Content-Security-Policy"] = _csp_conexoes(nonce)
    return response


def health() -> dict[str, str]:
    return {"status": "ok"}


def ready() -> JSONResponse:
    try:
        with system_session(timeout=READY_TIMEOUT) as conn:
            conn.execute("select 1")
    except (DatabaseError, RuntimeError):  # RuntimeError: pool não iniciado
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})


def create_app() -> FastAPI:
    app = FastAPI(lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    # O último registrado fica por fora: a recusa do CSRF também leva os cabeçalhos de segurança.
    app.middleware("http")(csrf_middleware)  # #149: vale para toda rota, inclusive as futuras
    app.middleware("http")(_security_headers)
    # Fora da autenticação; sem terminar em `z`, que o Cloud Run reserva (404 antes do app).
    app.get("/health")(health)
    app.get("/ready")(ready)
    app.get("/")(lambda: RedirectResponse("/inicio", status_code=303))
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    # Todo módulo de `finapp.web.routes` com `router` (A-T16…A-T21) entra sozinho, e sempre
    # atrás de `current_user`, mesmo que a rota esqueça.
    for info in sorted(pkgutil.iter_modules(routes.__path__), key=lambda i: i.name):
        module = importlib.import_module(f"{routes.__name__}.{info.name}")
        if isinstance(router := getattr(module, "router", None), APIRouter):
            app.include_router(router, dependencies=[Depends(current_user)])
    return app


app = create_app()
