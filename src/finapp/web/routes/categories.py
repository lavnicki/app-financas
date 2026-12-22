"""Tela Categorias: criar, renomear, arquivar e juntar (A-T19; R6).

O corpo dos formulários (urlencoded) é lido à mão: `Form`/`request.form()` exigiriam
`python-multipart`, que não é dependência do produto.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from finapp.db.repos import categories
from finapp.web.deps import db_session, templates
from finapp.web.forms import _form

router = APIRouter()
Conn = Annotated[Any, Depends(db_session)]
Form = Annotated[dict[str, str], Depends(_form)]
MAX_NAME = 80
ERRO_HTML = "X-Finapp-Erro-Html"  # lido por static/erros.js
_FALHAS = {
    "vazio": (422, "Informe um nome."),
    "longo": (422, f"O nome pode ter no máximo {MAX_NAME} caracteres."),
    "duplicado": (409, "Já existe uma categoria com esse nome."),
    "inexistente": (404, "Categoria não encontrada."),
    "invalida": (422, "Escolha uma categoria de destino ativa e diferente da origem."),
    "fallback": (409, "Essa categoria é o destino padrão: junte-a em outra em vez de arquivar."),
}


def _pagina(request: Request, conn: Any, falha: str | None = None) -> Response:
    status, erro = _FALHAS[falha] if falha else (200, None)
    ctx = {
        "request": request,
        "categorias": categories.list_categories(conn, True),
        "erro": erro,
        "fallback_key": categories.FALLBACK_KEY,
    }
    resposta = templates.TemplateResponse(request, "categories.html", ctx, status_code=status)
    if erro:  # só a página de erro desta tela: o `erros.js` troca o corpo por ela
        resposta.headers[ERRO_HTML] = "1"
    return resposta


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
    except categories.DuplicateName:  # nome repetido (índice único), também numa corrida
        return _pagina(request, conn, "duplicado")
    except categories.InvalidMergeError:
        return _pagina(request, conn, "invalida")
    except categories.FallbackArchiveError:
        return _pagina(request, conn, "fallback")
    return _ok() if achou is not False else _pagina(request, conn, "inexistente")


@router.get("/categorias")
def listar(request: Request, conn: Conn) -> Response:
    return _pagina(request, conn)


@router.post("/categorias")
def criar(request: Request, conn: Conn, form: Form) -> Response:
    nome, falha = _nome(form.get("name"))
    if falha:
        return _pagina(request, conn, falha)
    return _tentar(conn, request, lambda: categories.create_category(conn, nome))


@router.post("/categorias/{id}/renomear")
def renomear(id: UUID, request: Request, conn: Conn, form: Form) -> Response:
    nome, falha = _nome(form.get("name"))
    if falha:
        return _pagina(request, conn, falha)
    return _tentar(conn, request, lambda: categories.rename_category(conn, id, nome))


@router.post("/categorias/{id}/arquivar")
def arquivar(id: UUID, request: Request, conn: Conn) -> Response:
    return _tentar(conn, request, lambda: categories.archive_category(conn, id))


@router.post("/categorias/{id}/juntar")
def juntar(id: UUID, request: Request, conn: Conn, form: Form) -> Response:
    try:
        destino = UUID(form.get("destino", ""))
    except ValueError:
        return _pagina(request, conn, "invalida")
    return _tentar(conn, request, lambda: categories.merge_categories(conn, id, destino))
