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
from finapp.web.routes.installments import parcelas_por_dia

router = APIRouter()
PRIMEIRO, ULTIMO = date(1900, 1, 1), date(2099, 12, 1)  # os limites do padrão de `MES`
MES = Query(pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")
Item = tuple[Transaction, SpendTx]  # the date of the second is the day on which it counts


def _item(tx: Transaction, dia: date) -> Item:
    """Sem a competência: nas telas, o mês é o da data da compra (R13, A-T32f)."""
    return tx, SpendTx(tx.category_id, tx.amount, dia, None, tx.internal_kind, tx.removed_at)


def do_mes(conn: Any, month: date, parcelas: list[tuple[Transaction, date]]) -> list[Item]:
    """What the month's screens count: the postings dated in it, and the installments whose turn it
    is, wherever the bank dates them (`parcelas_por_dia`; R9, A-T38)."""
    ids = {t.id for t, _ in parcelas}
    itens = [_item(t, t.date) for t in transactions.list_by_date(conn, month) if t.id not in ids]
    inicio = month.replace(day=1)
    itens += [_item(t, dia) for t, dia in parcelas if dia.replace(day=1) == inicio]
    return sorted(itens, key=lambda i: (i[1].date, i[0].id))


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
        for t, gasto in do_mes(conn, month, parcelas_por_dia(conn))
        if t.category_id == categoria and spending.counts(gasto, month)
    ]
    return templates.TemplateResponse(request, "_tx_list.html", {"txs": txs})


def _curva(do: list[Item], do_anterior: list[Item], month: date) -> dict[str, Any] | None:
    """Compras acumuladas do mês e do anterior; no mês corrente, a comparação para em hoje."""
    hoje = fmt.hoje()
    if month > hoje:  # mês futuro: não há o que acumular até hoje
        return None
    ate = hoje.day if month == hoje.replace(day=1) else None
    antes = (month - timedelta(days=1)).replace(day=1)
    agora, passado = (
        spending.by_day([gasto for _, gasto in itens], m)
        for itens, m in ((do, month), (do_anterior, antes))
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
    nomes: dict[UUID | None, str] = {
        c.id: c.name for c in categories.list_categories(conn, include_archived=True)
    }
    antes = (month - timedelta(days=1)).replace(day=1)
    depois = (month + timedelta(days=31)).replace(day=1)
    ctx: dict[str, Any] = {"mes": month, "antes": antes, "depois": depois}
    ctx |= {"tem_antes": month > PRIMEIRO, "tem_depois": month < ULTIMO}
    ctx |= {"revisar": revisar, "nomes": nomes}
    if revisar == "internas":
        txs = transactions.list_by_date(conn, month)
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
    parcelas = parcelas_por_dia(conn)
    itens = do_mes(conn, month, parcelas)
    totais = spending.by_category([gasto for _, gasto in itens], month)
    ctx["totais"] = totais
    ctx["total"] = sum((r.total for r in totais), Decimal(0))
    if comparar:
        outro = mes_de(comparar)
        outros = spending.by_category([gasto for _, gasto in do_mes(conn, outro, parcelas)], outro)
        ctx["comparar"] = outro
        ctx["deltas"] = spending.compare(outros, totais)  # variação do `comparar` para `mes`
    ctx["parte"] = graficos.parte
    ctx["curva"] = curva = _curva(itens, do_mes(conn, antes, parcelas), month)
    ctx["depois_de_hoje"] = ctx["total"] - curva["soma_agora"] if curva else Decimal(0)
    return templates.TemplateResponse(request, "spending.html", ctx)
