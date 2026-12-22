"""Tela Início: saldo líquido e contas (R14, A-T16)."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from finapp.db.repos import accounts, connections
from finapp.rules.networth import NetWorthItem, is_stale, net_worth
from finapp.web import format as fmt
from finapp.web.deps import db_session, templates

router = APIRouter()
LOAN_PREFIX = "loan:"  # conta sintética criada para um empréstimo sem conta (A-T13)


def _now() -> datetime:
    return datetime.now(UTC)


def build_items(
    contas: list[accounts.AccountView], emprestimos: list[accounts.Loan]
) -> tuple[list[NetWorthItem], list[dict[str, Any]]]:
    """Itens da soma e linhas da tela; o `balance` de conta `loan` nunca entra (dívida uma vez)."""
    por_id = {c.id: c for c in contas}
    atuais = [e for e in emprestimos if e.missing_since is None]
    com_emprestimo = {e.account_id for e in atuais}
    itens: list[NetWorthItem] = []
    linhas: list[dict[str, Any]] = []

    def add(c: accounts.AccountView, kind: Any, valor: Decimal | None, nome: str) -> None:
        ausente = c.missing_since if kind != "loan" else None
        dados = c.model_dump(include={"last_success_at", "error_since"})
        itens.append(
            NetWorthItem(kind=kind, amount=valor, name=nome, missing_since=ausente, **dados)
        )
        linhas.append({"c": c, "nome": nome, "tipo": kind, "valor": valor, "ausente": ausente})

    for c in contas:
        nome = c.name or c.provider_account_id
        real = not c.provider_account_id.startswith(LOAN_PREFIX)
        if c.kind != "loan":
            add(c, c.kind, c.balance, nome)
        elif real and c.missing_since is None and c.id not in com_emprestimo:
            add(c, "loan", None, nome)  # financiamento sem empréstimo: dívida desconhecida
    por_conta = Counter(e.account_id for e in atuais)
    for e in atuais:
        if (dona := por_id.get(e.account_id)) is not None:
            nome = dona.name or dona.provider_account_id  # o mesmo fallback das contas
            if por_conta[e.account_id] > 1:  # dois empréstimos na conta: o id os distingue
                nome = f"{nome} ({e.provider_loan_id})"
            add(dona, "loan", e.outstanding, nome)
    return itens, linhas


@router.get("/inicio", response_class=HTMLResponse)
def inicio(request: Request, conn: Annotated[Any, Depends(db_session)]) -> HTMLResponse:
    now = _now()
    contas = accounts.list_accounts(conn)
    itens, linhas = build_items(contas, accounts.list_loans(conn))
    nw = net_worth(itens, now)
    conexoes = connections.list_connections(conn)
    com_erro = [c for c in conexoes if c.error_since is not None]
    stale = nw.stale or any(is_stale(c.last_success_at, c.error_since, now) for c in conexoes)
    for linha in linhas:
        c = linha["c"]
        cartao = c.kind == "credit_card" and c.missing_since is None
        linha["proxima"] = (
            accounts.next_bill(conn, c.id, now.astimezone(fmt.FUSO).date()) if cartao else None
        )
    ctx = {"nw": nw, "stale": stale, "linhas": linhas, "com_erro": com_erro, "brl": fmt.brl}
    return templates.TemplateResponse(request, "home.html", ctx)
