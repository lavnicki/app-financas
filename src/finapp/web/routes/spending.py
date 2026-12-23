"""Tela Gastos por categoria, comparação de meses e revisão das internas (A-T17; R13, R8)."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse

from finapp.db.repos import categories, transactions
from finapp.db.repos.transactions import Transaction
from finapp.rules import spending
from finapp.rules.spending import SpendTx
from finapp.web.deps import db_session, templates
from finapp.web.format import mes_de

router = APIRouter()
MES = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
# O CSP bloqueia script inline: o gráfico lê os dados dos atributos `data-*` do canvas.
GRAFICO_JS = """\
const el = document.getElementById("grafico-gastos");
if (el && window.Chart) {
  const rotulos = JSON.parse(el.dataset.rotulos), series = JSON.parse(el.dataset.series);
  new Chart(el, {type: "bar", data: {labels: rotulos, datasets: series}});
}
"""


def to_spend(tx: Transaction) -> SpendTx:
    return SpendTx(
        tx.category_id, tx.amount, tx.date, tx.competence_month, tx.internal_kind, tx.removed_at
    )


@router.get("/gastos/grafico.js")
def grafico_js() -> Response:
    return Response(GRAFICO_JS, media_type="text/javascript")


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
        for t in transactions.list_month(conn, month)
        if t.category_id == categoria and spending.counts(to_spend(t), month)
    ]
    return templates.TemplateResponse(request, "_tx_list.html", {"txs": txs})


@router.get("/gastos", response_class=HTMLResponse)
def gastos(
    request: Request,
    conn: Annotated[Any, Depends(db_session)],
    mes: Annotated[str | None, MES] = None,
    comparar: Annotated[str | None, MES] = None,
    revisar: Annotated[str | None, Query(pattern="^internas$")] = None,
) -> Response:
    month = mes_de(mes)
    txs = transactions.list_month(conn, month)
    nomes: dict[UUID | None, str] = {
        c.id: c.name for c in categories.list_categories(conn, include_archived=True)
    }
    ctx: dict[str, Any] = {"mes": month, "revisar": revisar, "nomes": nomes}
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
            [to_spend(t) for t in transactions.list_month(conn, outro)], outro
        )
        ctx["comparar"] = outro
        ctx["deltas"] = spending.compare(outros, totais)  # variação do `comparar` para `mes`
    series = [{"label": str(month)[:7], "data": [float(r.total) for r in totais]}]
    rotulos = [nomes.get(r.category_id, "Sem categoria") for r in totais]
    ctx["rotulos"], ctx["series"] = rotulos, series
    return templates.TemplateResponse(request, "spending.html", ctx)
