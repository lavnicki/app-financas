"""Corrigir a categoria de uma transação e desfazer uma marcação interna (A-T18; R7, R8, R9).

O corpo do formulário (urlencoded) é lido à mão, como em `categories.py`: `Form` exigiria
`python-multipart`, que não é dependência do produto.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from urllib.parse import parse_qs
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse

from finapp.db.repos import categories, purchases, rules, transactions
from finapp.db.repos.transactions import Transaction
from finapp.rules.categorize import reapply, rule_from_correction
from finapp.web.deps import db_session, templates

router = APIRouter()
Conn = Annotated[Any, Depends(db_session)]


def hoje() -> date:
    return date.today()


def _linha(request: Request, conn: Any, tx: Transaction, editar: bool = False) -> Response:
    cats = categories.list_categories(conn, include_archived=True)
    ctx = {"t": tx, "editar": editar, "cats": [c for c in cats if c.archived_at is None]}
    ctx["nomes"] = {c.id: c.name for c in cats}
    return templates.TemplateResponse(request, "_tx_row.html", ctx)


def _achar(conn: Any, id: UUID) -> Transaction:
    tx = transactions.get_transaction(conn, id)  # o RLS esconde a transação de outro usuário
    if tx is None:
        raise HTTPException(404, "transação não encontrada")
    return tx


@router.get("/tx/{id}", response_class=HTMLResponse)
def ver(id: UUID, request: Request, conn: Conn) -> Response:
    return _linha(request, conn, _achar(conn, id))


@router.get("/tx/{id}/categoria", response_class=HTMLResponse)
def editar(id: UUID, request: Request, conn: Conn) -> Response:
    return _linha(request, conn, _achar(conn, id), editar=True)


async def _form(request: Request) -> dict[str, str]:
    """Dependência assíncrona: a rota fica `def` (repositório síncrono) e só recebe o dict."""
    dados = parse_qs((await request.body()).decode("utf-8", "replace"), max_num_fields=20)
    return {k: v[0] for k, v in dados.items()}


@router.post("/tx/{id}/categoria", response_class=HTMLResponse)
def corrigir(
    id: UUID,
    request: Request,
    conn: Conn,
    form: Annotated[dict[str, str], Depends(_form)],
    hoje: Annotated[date, Depends(hoje)],
) -> Response:
    try:
        categoria = UUID(form.get("category_id", ""))
    except ValueError:
        raise HTTPException(422, "escolha uma categoria") from None
    try:
        with conn.transaction():
            # `correct_category` toma a trava de categorização antes de tudo; a regra e o
            # reaplicar vêm depois dela, na mesma transação.
            if not purchases.correct_category(conn, id, categoria):
                raise HTTPException(404, "transação não encontrada")
            tx = _achar(conn, id)
            if tx.merchant_norm:
                regra = rule_from_correction(tx.merchant_norm, categoria)
                rules.upsert_rule(conn, regra.merchant_norm, categoria, id)
                mes = hoje.replace(day=1)
                for outra in reapply(
                    regra, transactions.list_by_merchant_from(conn, tx.merchant_norm, mes), hoje
                ):
                    transactions.set_category(conn, outra, categoria, "rule")
    except LookupError:
        raise HTTPException(422, "categoria inexistente ou arquivada") from None
    return _linha(request, conn, _achar(conn, id))


@router.post("/tx/{id}/interna/desfazer", response_class=HTMLResponse)
def desfazer(id: UUID, request: Request, conn: Conn) -> Response:
    tx = _achar(conn, id)
    for lado in (id, tx.internal_pair_id):
        if lado is not None:
            transactions.set_internal(conn, lado, None, "user", None)
    return _linha(request, conn, _achar(conn, id))
