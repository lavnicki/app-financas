"""Tela Categorias: criar, renomear, arquivar e juntar (A-T19; R6).

O corpo dos formulários (urlencoded) é lido à mão: `Form`/`request.form()` exigiriam
`python-multipart`, que não é dependência do produto.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import parse_qs
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from finapp.db import DatabaseError
from finapp.db.repos import categories
from finapp.web.deps import db_session, templates

router = APIRouter()
Conn = Annotated[Any, Depends(db_session)]
MAX_NAME = 80
_FALHAS = {
    "vazio": (422, "Informe um nome."),
    "longo": (422, f"O nome pode ter no máximo {MAX_NAME} caracteres."),
    "duplicado": (409, "Já existe uma categoria com esse nome."),
    "inexistente": (404, "Categoria não encontrada."),
    "invalida": (422, "Escolha uma categoria de destino ativa e diferente da origem."),
    "fallback": (409, "Essa categoria é o destino padrão: junte-a em outra em vez de arquivar."),
}


async def _form(request: Request) -> dict[str, str]:
    dados = parse_qs((await request.body()).decode("utf-8", "replace"), max_num_fields=20)
    return {k: v[0] for k, v in dados.items()}


def _pagina(request: Request, conn: Any, falha: str | None = None) -> Response:
    status, erro = _FALHAS[falha] if falha else (200, None)
    ctx = {"request": request, "categorias": categories.list_categories(conn, True), "erro": erro}
    return templates.TemplateResponse(request, "categories.html", ctx, status_code=status)


def _nome(valor: str | None) -> tuple[str, str | None]:
    nome = " ".join((valor or "").split())
    return nome, "vazio" if not nome else "longo" if len(nome) > MAX_NAME else None


def _ok() -> Response:
    return RedirectResponse("/categorias", status_code=303)


def _tentar(conn: Any, request: Request, acao: Any) -> Response:
    """Roda `acao` num savepoint: nome repetido ou categoria inválida não derruba a transação."""
    try:
        with conn.transaction():
            achou = acao()
    except DatabaseError:  # nome repetido (índice único) numa corrida
        return _pagina(request, conn, "duplicado")
    except LookupError:
        return _pagina(request, conn, "invalida")
    except ValueError:
        return _pagina(request, conn, "fallback")
    return _ok() if achou is not False else _pagina(request, conn, "inexistente")


@router.get("/categorias")
def listar(request: Request, conn: Conn) -> Response:
    return _pagina(request, conn)


@router.post("/categorias")
async def criar(request: Request, conn: Conn) -> Response:
    nome, falha = _nome((await _form(request)).get("name"))
    if falha:
        return _pagina(request, conn, falha)
    return _tentar(conn, request, lambda: categories.create_category(conn, nome))


@router.post("/categorias/{id}/renomear")
async def renomear(id: UUID, request: Request, conn: Conn) -> Response:
    nome, falha = _nome((await _form(request)).get("name"))
    if falha:
        return _pagina(request, conn, falha)
    return _tentar(conn, request, lambda: categories.rename_category(conn, id, nome))


@router.post("/categorias/{id}/arquivar")
def arquivar(id: UUID, request: Request, conn: Conn) -> Response:
    return _tentar(conn, request, lambda: categories.archive_category(conn, id))


@router.post("/categorias/{id}/juntar")
async def juntar(id: UUID, request: Request, conn: Conn) -> Response:
    try:
        destino = UUID((await _form(request)).get("destino", ""))
    except ValueError:
        return _pagina(request, conn, "invalida")
    return _tentar(conn, request, lambda: categories.merge_categories(conn, id, destino))
