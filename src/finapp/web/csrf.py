"""Proteção CSRF (#149): recusa método que muda estado vindo de outro site.

Atrás do IAP a sessão vai por cookie, então um formulário em outro site conseguiria
postar aqui com as credenciais do usuário. A regra usa os headers que o navegador
preenche e a página não controla: `Sec-Fetch-Site` e, na falta dele, `Origin`.
Sem nenhum dos dois (cliente fora do navegador), a requisição passa.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from fastapi import Request, Response
from fastapi.responses import PlainTextResponse

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})


def _same_host(origin: str, host: str) -> bool:
    """Compara host e porta do `Origin` com o `Host`; o esquema não entra (TLS termina antes)."""
    if not host:
        return False
    try:
        netloc = urlsplit(origin).netloc
    except ValueError:
        return False
    return bool(netloc) and netloc.lower() == host.strip().lower()


def is_allowed(method: str, sec_fetch_site: str | None, origin: str | None, host: str) -> bool:
    if method.upper() in SAFE_METHODS:
        return True
    if sec_fetch_site is not None:
        return sec_fetch_site.strip().lower() in ALLOWED_FETCH_SITES
    if origin is not None:
        return origin.strip() != "null" and _same_host(origin.strip(), host)
    return True


async def csrf_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    headers = request.headers
    if not is_allowed(
        request.method,
        headers.get("sec-fetch-site"),
        headers.get("origin"),
        headers.get("host", ""),
    ):
        return PlainTextResponse("Requisição recusada.", status_code=403)
    return await call_next(request)
