"""Tela Início: saldo líquido e contas (R14, A-T16)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from finapp.db.repos import accounts, connections
from finapp.rules.networth import NetWorthItem, is_stale, net_worth
from finapp.web.deps import db_session, templates

router = APIRouter()
LOAN_PREFIX = "loan:"  # conta sintética criada para um empréstimo sem conta (A-T13)


def _now() -> datetime:
    return datetime.now(UTC)


def brl(valor: Decimal | None) -> str:
    if valor is None:
        return "não informado"
    texto = f"{abs(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if valor < 0 else ''}R$ {texto}"


def build_items(
    contas: list[accounts.AccountView], emprestimos: list[accounts.Loan]
) -> tuple[list[NetWorthItem], list[dict[str, Any]]]:
    """Itens da soma e linhas da tela. O `balance` de conta `loan` nunca entra: a dívida vem
    de `list_loans`, uma vez só."""
    por_id = {c.id: c for c in contas}
    atuais = [e for e in emprestimos if e.missing_since is None]
    com_emprestimo = {e.account_id for e in atuais}
    itens: list[NetWorthItem] = []
    linhas: list[dict[str, Any]] = []

    def item(c: accounts.AccountView, kind: Any, valor: Decimal | None, nome: str) -> None:
        itens.append(
            NetWorthItem(
                kind=kind,
                amount=valor,
                last_success_at=c.last_success_at,
                error_since=c.error_since,
                name=nome,
                missing_since=c.missing_since if kind != "loan" else None,
            )
        )

    for c in contas:
        nome = c.name or c.provider_account_id
        if c.kind == "loan":
            real = not c.provider_account_id.startswith(LOAN_PREFIX)
            if real and c.missing_since is None and c.id not in com_emprestimo:
                item(c, "loan", None, nome)  # financiamento sem empréstimo: dívida desconhecida
                linhas.append({"c": c, "nome": nome, "tipo": "Financiamento", "valor": None})
            continue
        item(c, c.kind, c.balance, nome)
        linhas.append({"c": c, "nome": nome, "tipo": c.kind, "valor": c.balance})
    for e in atuais:
        dona = por_id.get(e.account_id)
        if dona is None:
            continue
        nome = dona.name or "Financiamento"
        item(dona, "loan", e.outstanding, nome)
        linhas.append({"c": dona, "nome": nome, "tipo": "Financiamento", "valor": e.outstanding})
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
        linha["proxima"] = (
            accounts.next_bill(conn, c.id, now.date())
            if c.kind == "credit_card" and c.missing_since is None
            else None
        )
    ctx = {"nw": nw, "stale": stale, "linhas": linhas, "com_erro": com_erro, "brl": brl}
    return templates.TemplateResponse(request, "home.html", ctx)
