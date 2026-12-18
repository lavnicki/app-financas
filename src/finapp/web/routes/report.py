"""Relatório do mês: M1, M2 e conciliação das faturas (A-T21; R7, R13, NF10)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse

from finapp.db.repos import accounts, transactions
from finapp.db.repos.transactions import Transaction
from finapp.rules.report import MonthReport, ReportBill, ReportTx, month_report
from finapp.web.deps import db_session, templates
from finapp.web.routes.spending import _brl, _mes

router = APIRouter()
MES_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
META_M1 = 10  # % de transações corrigidas, no máximo

templates.env.filters["brl"] = _brl  # o mesmo formato da tela Gastos


def _meses_ao_redor(mes: date) -> list[date]:
    anterior = (mes - timedelta(days=1)).replace(day=1)
    return [anterior, mes, (mes + timedelta(days=32)).replace(day=1)]


def build_report(conn: Any, month: date) -> MonthReport:
    """Carrega o que o mês precisa (a janela dos pagamentos passa para os meses vizinhos)."""
    contas = {a.id: a for a in accounts.list_accounts(conn)}
    faturas = [
        b
        for a in contas.values()
        if a.kind == "credit_card"
        for b in accounts.list_bills(conn, a.id)
    ]
    # `list_month` já cobre o mês e os vizinhos; as linhas das faturas vêm por `bill_id`.
    por_id: dict[UUID, Transaction] = {}
    for m in _meses_ao_redor(month):
        por_id.update({t.id: t for t in transactions.list_month(conn, m)})
    for b in faturas:
        if b.due_date and b.due_date.replace(day=1) == month:
            por_id.update({t.id: t for t in transactions.list_by_bill(conn, b.account_id, b.id)})
    txs = [
        ReportTx(
            t.id,
            contas[t.account_id].kind,
            t.bill_id,
            t.amount,
            t.date,
            t.competence_month,
            t.provider_category,
            t.category_source,
            t.internal_kind,
            t.removed_at,
            t.category_id,
        )
        for t in por_id.values()
        if t.account_id in contas
    ]
    return month_report(month, txs, [ReportBill(b.id, b.due_date, b.total_amount) for b in faturas])


@router.get("/relatorio", response_class=HTMLResponse)
def relatorio(
    request: Request,
    conn: Annotated[Any, Depends(db_session)],
    mes: str | None = None,
) -> Response:
    if mes is not None and not MES_RE.fullmatch(mes):
        raise HTTPException(status_code=400, detail="mês inválido (use AAAA-MM)")
    month = _mes(mes)
    rep = build_report(conn, month)
    taxa = None if rep.correction_rate is None else rep.correction_rate * 100
    ctx = {
        "mes": month, "rep": rep, "taxa": taxa, "meta_m1": META_M1,
        "avisos": [c for c in rep.reconciliation if c.diff != 0],
    }  # fmt: skip
    return templates.TemplateResponse(request, "report.html", ctx)
