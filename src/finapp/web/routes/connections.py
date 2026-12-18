"""Tela Conexões e fluxo do Pluggy Connect (A-T20b; R1, R3, R5, R19).

O `itemId` e o token do widget são sensíveis: nunca vão para logs nem para respostas de erro.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from finapp.config import Settings
from finapp.db.repos import connections
from finapp.providers.base import DataProvider
from finapp.providers.pluggy import PluggyError, PluggyProvider
from finapp.web.deps import CurrentUser, app_settings, current_user, db_session, templates

router = APIRouter()
Conn = Annotated[Any, Depends(db_session)]
User = Annotated[CurrentUser, Depends(current_user)]
_GENERICO = {
    400: "Requisição inválida.",
    403: "Item não liberado.",
    404: "Item não encontrado.",
    502: "Provedor indisponível.",
}


def get_provider(s: Annotated[Settings, Depends(app_settings)]) -> Iterator[DataProvider]:
    """Provedor real da Pluggy; sem credenciais configuradas, o app responde 502 genérico."""
    if not (s.pluggy_client_id and s.pluggy_client_secret):
        raise HTTPException(502, _GENERICO[502])
    with PluggyProvider(s.pluggy_client_id, s.pluggy_client_secret) as provider:
        yield provider


Provider = Annotated[DataProvider, Depends(get_provider)]


def _erro(status: int) -> JSONResponse:
    return JSONResponse({"erro": _GENERICO[status]}, status_code=status)


@router.get("/conexoes")
def listar(request: Request, conn: Conn) -> Response:
    # O middleware de cabeçalhos lê o nonce daqui para emitir a CSP desta página.
    request.state.csp_nonce = nonce = secrets.token_urlsafe(16)
    ctx = {"request": request, "conexoes": connections.list_connections(conn), "nonce": nonce}
    return templates.TemplateResponse(request, "connections.html", ctx)


@router.post("/conexoes/token")
def token(user: User, provider: Provider) -> Response:
    try:
        valor = provider.create_connect_token(client_user_id=str(user.id))
    except PluggyError:
        return _erro(502)
    return JSONResponse({"token": valor}, headers={"Cache-Control": "no-store"})


def _cadastrar(conn: Any, user: CurrentUser, provider: DataProvider, item_id: str) -> Response:
    """R19: só grava o item que a Pluggy diz ser deste usuário (`clientUserId`)."""
    try:
        item = provider.get_item(item_id)
    except LookupError:
        return _erro(404)
    except PluggyError:
        return _erro(502)
    if item.client_user_id != str(user.id):
        return _erro(403)
    connections.upsert_connection(conn, item.id, item.institution, item.status)
    return JSONResponse({"status": "ok"}, status_code=201)


@router.post("/conexoes")
async def cadastrar(request: Request, user: User, conn: Conn, provider: Provider) -> Response:
    dados = parse_qs((await request.body()).decode("utf-8", "replace"), max_num_fields=10)
    item_id = dados.get("itemId", [""])[0].strip()
    if not item_id or len(item_id) > 200:
        return _erro(400)
    return await run_in_threadpool(_cadastrar, conn, user, provider, item_id)
