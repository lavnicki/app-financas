"""Tela Parcelas: o que falta pagar das compras parceladas no cartão (R12, A-T34a)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from finapp.db.repos import accounts, transactions
from finapp.db.repos.transactions import Transaction
from finapp.rules.commitments import (
    Bill,
    Commitment,
    NextBill,
    Parcel,
    by_month,
    commitments,
    credits_since,
    next_bill,
)
from finapp.rules.installments import spending_dates
from finapp.web import format as fmt
from finapp.web import graficos
from finapp.web.deps import db_session, templates

router = APIRouter()


def hoje() -> date:
    return fmt.hoje()


def rotulos(contas: list[accounts.AccountView]) -> dict[UUID, str]:
    """Nome de cada cartão; os homônimos levam o fim do id do banco (que não muda), com ao menos
    4 caracteres e tantos quantos bastem para distinguir todos."""
    grupos = defaultdict(list)
    for c in contas:
        if c.kind == "credit_card":
            grupos[c.name or "Cartão"].append(c)
    saida = {}
    for nome, iguais in grupos.items():
        ids, n = [c.provider_account_id for c in iguais], 4
        while len({i[-n:] for i in ids}) < len(set(ids)):
            n += 1
        for c in iguais:
            saida[c.id] = nome if len(iguais) == 1 else f"{nome} ({c.provider_account_id[-n:]})"
    return saida


def _parcela(t: Transaction, vencimentos: dict[UUID, date]) -> Parcel:
    return Parcel(
        merchant=t.merchant_norm or t.description or "Sem descrição",
        day=t.date,
        amount=-t.amount,
        no=t.installment_no or 1,
        total=t.installment_total or 1,
        bill_due=vencimentos.get(t.bill_id) if t.bill_id else None,
        id=t.id,
    )


def parcelas_por_dia(conn: Any) -> list[tuple[Transaction, date]]:
    """The installments of every card, also of one the bank stopped listing, each with the day on
    which it counts in Gastos and Início (R9, A-T38)."""
    por_conta = defaultdict(list)
    for t in transactions.list_installments(conn):
        por_conta[t.account_id].append(t)
    saida = []
    for id, txs in por_conta.items():
        vencimentos = {b.id: b.due_date for b in accounts.list_bills(conn, id) if b.due_date}
        dias = spending_dates(_parcela(t, vencimentos) for t in txs)
        saida += [(t, dias[t.id]) for t in txs]
    return saida


def por_cartao(conn: Any, dia: date) -> dict[UUID, tuple[NextBill, list[Commitment]]]:
    """A próxima fatura e as compras a pagar de cada cartão que o banco ainda lista."""
    parcelas = defaultdict(list)
    for t in transactions.list_installments(conn):
        parcelas[t.account_id].append(t)
    cartoes = {
        c.id: {
            b.id: Bill(b.due_date, b.close_date, b.total_amount)
            for b in accounts.list_bills(conn, c.id)
            if b.due_date
        }
        for c in accounts.list_accounts(conn)
        if c.kind == "credit_card" and c.missing_since is None
    }
    creditos = defaultdict(list)
    inicios = [d for f in cartoes.values() if (d := credits_since(f.values(), dia))]
    for t in transactions.list_active_from(conn, min(inicios)) if inicios else []:
        if t.internal_kind == "bill_payment" and t.status == "posted" and t.amount > 0:
            creditos[t.account_id].append((t.date, t.amount))
    saida = {}
    for id, faturas in cartoes.items():
        proxima = next_bill(faturas.values(), creditos[id], dia)
        vencimentos = {k: f.due for k, f in faturas.items()}
        lista = [_parcela(t, vencimentos) for t in parcelas[id]]
        saida[id] = proxima, commitments(lista, proxima.month, proxima.open_month)
    return saida


@router.get("/parcelas", response_class=HTMLResponse)
def parcelas(
    request: Request,
    conn: Annotated[Any, Depends(db_session)],
    dia: Annotated[date, Depends(hoje)],
) -> HTMLResponse:
    nomes = rotulos(accounts.list_accounts(conn))
    cartoes = [(nomes[k], v) for k, (_, v) in por_cartao(conn, dia).items() if v]
    todas = [(nome, c) for nome, compras in cartoes for c in compras]
    todas.sort(key=lambda x: (x[1].last_month, x[1].due), reverse=True)
    total = by_month([c for _, c in todas])
    maior = max(total.values(), default=Decimal(0))
    cada = [(nome, by_month(v)) for nome, v in cartoes]
    meses = [
        {
            "mes": m,
            "valor": v,
            "parte": graficos.parte(v, maior),
            "cartoes": [(n, d[m]) for n, d in cada if d.get(m)] if len(cada) > 1 else [],
        }
        for m, v in total.items()
    ]
    ctx = {"compras": todas, "meses": meses, "varios": len(cada) > 1}
    ctx["total"] = sum(total.values(), Decimal(0))
    return templates.TemplateResponse(request, "installments.html", ctx)
