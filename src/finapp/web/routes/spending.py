"""Tela Gastos por categoria, comparação de meses e revisão das internas (A-T17; R13, R8)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse

from finapp.db.repos import categories, transactions
from finapp.db.repos.transactions import Transaction
from finapp.rules import spending
from finapp.rules.spending import SpendTx
from finapp.web import format as fmt
from finapp.web import graficos
from finapp.web.deps import db_session, templates
from finapp.web.format import mes_de

router = APIRouter()
PRIMEIRO, ULTIMO = date(1900, 1, 1), date(2099, 12, 1)  # os limites do padrão de `MES`
MES = Query(pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")


def to_spend(tx: Transaction) -> SpendTx:
    """Sem a competência: nas telas, o mês é o da data da compra (R13, A-T32f)."""
    return SpendTx(tx.category_id, tx.amount, tx.date, None, tx.internal_kind, tx.removed_at)


@router.get("/gastos/transacoes", response_class=HTMLResponse)
def transacoes(
    request: Request,
    conn: Annotated[Any, Depends(db_session)],
    mes: Annotated[str, MES],
    categoria: UUID | None = None,
) -> Response:
    """Lista expansível de uma categoria (HTMX); sem `categoria`, as sem categoria."""
    month = mes_de(mes)
    # Gasto positivo, como a tabela e o total; as listas de revisão mostram o valor com sinal.
    txs = [
        t.model_copy(update={"amount": abs(t.amount)})
        for t in transactions.list_by_date(conn, month)
        if t.category_id == categoria and spending.counts(to_spend(t), month)
    ]
    return templates.TemplateResponse(request, "_tx_list.html", {"txs": txs})


def _curva(conn: Any, month: date, antes: date) -> dict[str, Any] | None:
    """Compras acumuladas do mês e do anterior; no mês corrente, a comparação para em hoje."""
    hoje = fmt.hoje()
    if month > hoje:  # mês futuro: não há o que acumular até hoje
        return None
    ate = hoje.day if month == hoje.replace(day=1) else None
    agora, passado = (
        spending.by_day([to_spend(t) for t in transactions.list_by_date(conn, m)], m)
        for m in (month, antes)
    )
    linha_agora, linha_antes = graficos.curvas(agora[:ate], passado[:ate])
    return {
        "ate": ate,
        "ate_antes": len(passado[:ate]),  # the previous month may be shorter
        "agora": linha_agora,
        "antes": linha_antes,
        "soma_agora": sum(agora[:ate], Decimal(0)),
        "soma_antes": sum(passado[:ate], Decimal(0)),
    }


@router.get("/gastos", response_class=HTMLResponse)
def gastos(
    request: Request,
    conn: Annotated[Any, Depends(db_session)],
    mes: Annotated[str | None, MES] = None,
    comparar: Annotated[str | None, MES] = None,
    revisar: Annotated[str | None, Query(pattern="^internas$")] = None,
) -> Response:
    month = mes_de(mes)
    txs = transactions.list_by_date(conn, month)
    nomes: dict[UUID | None, str] = {
        c.id: c.name for c in categories.list_categories(conn, include_archived=True)
    }
    antes = (month - timedelta(days=1)).replace(day=1)
    depois = (month + timedelta(days=31)).replace(day=1)
    ctx: dict[str, Any] = {"mes": month, "antes": antes, "depois": depois}
    ctx |= {"tem_antes": month > PRIMEIRO, "tem_depois": month < ULTIMO}
    ctx |= {"revisar": revisar, "nomes": nomes}
    if revisar == "internas":
        ctx["candidatos"] = [
            t
            for t in txs
            if t.internal_kind is None
            and t.internal_source != "user"
            and t.internal_pair_id is None
            and t.removed_at is None
            and spending.is_internal_candidate(t.provider_category)
        ]
        ctx["automaticas"] = [
            t
            for t in txs
            if t.internal_kind is not None and t.internal_source == "auto" and t.removed_at is None
        ]
        return templates.TemplateResponse(request, "spending.html", ctx)
    totais = spending.by_category([to_spend(t) for t in txs], month)
    ctx["totais"] = totais
    ctx["total"] = sum((r.total for r in totais), Decimal(0))
    if comparar:
        outro = mes_de(comparar)
        outros = spending.by_category(
            [to_spend(t) for t in transactions.list_by_date(conn, outro)], outro
        )
        ctx["comparar"] = outro
        ctx["deltas"] = spending.compare(outros, totais)  # variação do `comparar` para `mes`
    ctx["parte"] = graficos.parte
    ctx["curva"] = curva = _curva(conn, month, antes)
    ctx["depois_de_hoje"] = ctx["total"] - curva["soma_agora"] if curva else Decimal(0)
    return templates.TemplateResponse(request, "spending.html", ctx)
