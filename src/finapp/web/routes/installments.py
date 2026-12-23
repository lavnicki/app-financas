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
from finapp.rules.commitments import Commitment, Parcel, bill_months, by_month, commitments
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


def por_cartao(conn: Any, dia: date) -> dict[UUID, list[Commitment]]:
    """Compras a pagar de cada cartão que o banco ainda lista."""
    parcelas = defaultdict(list)
    for t in transactions.list_installments(conn):
        parcelas[t.account_id].append(t)
    saida = {}
    for c in accounts.list_accounts(conn):
        if c.kind != "credit_card" or c.missing_since is not None:
            continue
        vence = {b.id: b.due_date for b in accounts.list_bills(conn, c.id) if b.due_date}
        lista = [
            Parcel(
                merchant=t.merchant_norm or t.description or "Sem descrição",
                day=t.date,
                amount=-t.amount,
                no=t.installment_no or 1,
                total=t.installment_total or 1,
                bill_due=vence.get(t.bill_id) if t.bill_id else None,
            )
            for t in parcelas[c.id]
        ]
        saida[c.id] = commitments(lista, *bill_months(vence.values(), dia))
    return saida


@router.get("/parcelas", response_class=HTMLResponse)
def parcelas(
    request: Request,
    conn: Annotated[Any, Depends(db_session)],
    dia: Annotated[date, Depends(hoje)],
) -> HTMLResponse:
    nomes = rotulos(accounts.list_accounts(conn))
    cartoes = [(nomes[k], v) for k, v in por_cartao(conn, dia).items() if v]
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
