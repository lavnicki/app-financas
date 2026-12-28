"""Tela Início: o que sobra depois da fatura, saldo líquido e contas (R14, A-T16, A-T34c)."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from finapp.db.repos import accounts, connections
from finapp.rules import spending
from finapp.rules.commitments import Commitment, NextBill, bill_amount
from finapp.rules.networth import NetWorth, NetWorthItem, is_stale, net_worth
from finapp.web import format as fmt
from finapp.web import graficos
from finapp.web.deps import db_session, templates
from finapp.web.routes.installments import parcelas_por_dia, por_cartao, rotulos
from finapp.web.routes.spending import do_mes

router = APIRouter()
LOAN_PREFIX = "loan:"  # conta sintética criada para um empréstimo sem conta (A-T13)


def _now() -> datetime:
    return datetime.now(UTC)


def _nome(c: accounts.AccountView) -> str:
    """Nome da conta; sem nome, o empréstimo mostra só o fim do id, para se distinguir."""
    if c.name:
        return c.name
    pid = c.provider_account_id
    return f"Financiamento final {pid[-4:]}" if pid.startswith(LOAN_PREFIX) else pid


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
        linha = {"c": c, "nome": nome, "tipo": kind, "valor": valor, "ausente": ausente}
        linhas.append(linha | {"zerado": kind == "loan" and valor == 0})

    for c in contas:
        nome = _nome(c)
        real = not c.provider_account_id.startswith(LOAN_PREFIX)
        if c.kind != "loan":
            add(c, c.kind, c.balance, nome)
        elif real and c.missing_since is None and c.id not in com_emprestimo:
            add(c, "loan", None, nome)  # financiamento sem empréstimo: dívida desconhecida
    por_conta = Counter(e.account_id for e in atuais)
    for e in atuais:
        if (dona := por_id.get(e.account_id)) is not None:
            nome = _nome(dona)
            if por_conta[e.account_id] > 1:  # dois empréstimos na conta: o id os distingue
                nome = f"{nome} ({e.provider_loan_id[-4:]})"
            add(dona, "loan", e.outstanding, nome)
    return itens, linhas


def resumo(
    contas: list[accounts.AccountView],
    cartoes: dict[UUID, tuple[NextBill, list[Commitment]]],
    nw: NetWorth,
) -> dict[str, Any]:
    """O destaque: quanto sobra depois da próxima fatura de cada cartão (R14, A-T34c).
    `sobra - seguintes - financiamentos` é sempre o saldo líquido."""
    tenho, seguintes, soma = nw.by_kind["checking"], Decimal(0), Decimal(0)
    faturas: list[dict[str, Any]] = []
    nomes = rotulos(contas)
    for c in contas:
        if c.id not in cartoes or c.balance is None:
            continue
        proxima, compras = cartoes[c.id]
        valor, estimada = bill_amount(c.balance, proxima, compras)
        tenho += max(-c.balance, Decimal(0))
        seguintes += max(c.balance, Decimal(0)) - valor
        soma += valor
        if c.balance > 0:
            faturas.append(
                {"nome": nomes[c.id], "due": proxima.due, "valor": valor, "est": estimada}
            )
    return {
        "tenho": tenho,
        "faturas": faturas,
        "sobra": tenho - soma,
        "seguintes": seguintes,
        "financiamentos": -nw.by_kind["loan"],
    }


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
    hoje = now.astimezone(fmt.FUSO).date()
    dias = spending.by_day([gasto for _, gasto in do_mes(conn, hoje, parcelas_por_dia(conn))], hoje)
    ctx = {
        "nw": nw,
        "stale": stale,
        "linhas": linhas,
        "com_erro": com_erro,
        "resumo": resumo(contas, por_cartao(conn, hoje), nw),
        "hoje": hoje,
        "gasto_mes": sum(dias, Decimal(0)),
        "barras": graficos.barras(dias, hoje.day),
    }
    return templates.TemplateResponse(request, "home.html", ctx)
