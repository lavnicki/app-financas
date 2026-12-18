"""Relatório do mês (A-T21; R7, R13, NF10, M1, M2). Puro: sem I/O nem relógio.

- **M1:** `correction_rate` = elegíveis com `category_source == "user"` ÷ elegíveis (os dois termos
  sobre o mesmo conjunto); a origem `installment` (herdada entre parcelas) não é correção.
- **NF10:** por fatura com vencimento no mês, `diff = total - soma das linhas` (valores de gasto).
- **M2:** `app_side` (o gasto da tela Gastos) contra `statement_side` (faturas do mês + débitos da
  conta corrente do mês, sem transferências internas e sem pagamentos de fatura). Os pagamentos são
  achados só por evidência independente da marca `bill_payment` (que a A-T11 pode pôr numa compra
  comum): (a) categoria do provedor, associada à fatura da janela; (b) um débito de valor igual por
  fatura sem pagamento em (a).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from uuid import UUID

from finapp.rules import spending
from finapp.rules.internal import (
    BILL_PAYMENT_CATEGORIES,
    DIAS_ANTES_DO_VENCIMENTO,
    DIAS_DEPOIS_DO_VENCIMENTO,
)
from finapp.rules.spending import SpendTx

ZERO = Decimal(0)


@dataclass(frozen=True)
class ReportTx:
    id: UUID
    account_kind: Literal["checking", "credit_card", "loan"]
    bill_id: UUID | None
    amount: Decimal
    date: dt.date
    competence_month: dt.date | None
    provider_category: str | None
    category_source: str | None
    internal_kind: str | None
    removed_at: dt.datetime | None
    category_id: UUID | None = None


@dataclass(frozen=True)
class ReportBill:
    """Fatura de cartão."""

    id: UUID
    due_date: dt.date | None
    total_amount: Decimal | None


@dataclass(frozen=True)
class BillCheck:
    bill_id: UUID
    total: Decimal
    sum_lines: Decimal
    diff: Decimal  # total - sum_lines


@dataclass(frozen=True)
class MonthCheck:
    app_side: Decimal
    statement_side: Decimal
    diff: Decimal  # app_side - statement_side


@dataclass(frozen=True)
class MonthReport:
    total_spent: Decimal
    correction_rate: Decimal | None  # fração (0.2 = 20%); None sem transações elegíveis
    reconciliation: list[BillCheck]
    m2: MonthCheck


def _spend(tx: ReportTx) -> SpendTx:
    return SpendTx(
        tx.category_id, tx.amount, tx.date, tx.competence_month, tx.internal_kind, tx.removed_at
    )


def _na_janela(d: dt.date, due: dt.date) -> bool:
    return (
        due - dt.timedelta(days=DIAS_ANTES_DO_VENCIMENTO)
        <= d
        <= due + dt.timedelta(days=DIAS_DEPOIS_DO_VENCIMENTO)
    )


def _conhecidas(bills: Iterable[ReportBill]) -> list[tuple[dt.date, Decimal, UUID]]:
    return sorted(
        (b.due_date, b.total_amount, b.id)
        for b in bills
        if b.due_date is not None and b.total_amount is not None
    )


def payment_ids(txs: Iterable[ReportTx], bills: Iterable[ReportBill]) -> set[UUID]:
    """Débitos da conta corrente que pagam fatura, por evidência independente da marca."""
    debitos = sorted(
        (
            t
            for t in txs
            if t.account_kind == "checking"
            and t.amount < 0
            and t.removed_at is None
            and t.internal_kind != "transfer"
        ),
        key=lambda t: (t.date, str(t.id)),
    )
    faturas = _conhecidas(bills)
    pagamentos: set[UUID] = set()
    associadas: set[UUID] = set()
    for t in debitos:  # (a) categoria do provedor
        if t.provider_category not in BILL_PAYMENT_CATEGORIES:
            continue
        pagamentos.add(t.id)
        na_janela = [f for f in faturas if _na_janela(t.date, f[0])]
        if na_janela:
            _, _, bill_id = min(
                na_janela, key=lambda f: (f[1] != -t.amount, abs((f[0] - t.date).days), str(f[2]))
            )
            associadas.add(bill_id)
    for (
        due,
        total,
        bill_id,
    ) in faturas:  # (b) um débito de valor igual por fatura ainda sem pagamento
        if bill_id in associadas:
            continue
        achados = [
            t
            for t in debitos
            if t.id not in pagamentos and -t.amount == total and _na_janela(t.date, due)
        ]
        if achados:
            escolhido = min(achados, key=lambda t: (abs((due - t.date).days), str(t.id)))
            pagamentos.add(escolhido.id)
    return pagamentos


def month_report(
    month: dt.date, txs: Iterable[ReportTx], bills: Iterable[ReportBill]
) -> MonthReport:
    """`txs` deve trazer o mês, as linhas das faturas do mês e os débitos até 10 dias antes e
    3 depois dos vencimentos; `bills`, as faturas de cartão do usuário."""
    mes = month.replace(day=1)
    txs, bills = list(txs), list(bills)
    gasto = sum((-t.amount for t in txs if spending.counts(_spend(t), mes)), ZERO)

    elegiveis = [
        t
        for t in txs
        if t.removed_at is None and t.internal_kind is None and spending.month_of(_spend(t)) == mes
    ]
    corrigidas = sum(1 for t in elegiveis if t.category_source == "user")
    taxa = Decimal(corrigidas) / Decimal(len(elegiveis)) if elegiveis else None

    do_mes = [b for b in bills if b.due_date and b.due_date.replace(day=1) == mes]
    do_mes = [b for b in do_mes if b.total_amount is not None]
    conciliacao = []
    for b in sorted(do_mes, key=lambda b: (b.due_date or mes, str(b.id))):
        assert b.total_amount is not None
        linhas = sum((-t.amount for t in txs if t.bill_id == b.id and t.removed_at is None), ZERO)
        conciliacao.append(BillCheck(b.id, b.total_amount, linhas, b.total_amount - linhas))

    pagos = payment_ids(txs, bills)
    debitos = sum(
        (
            -t.amount
            for t in txs
            if t.account_kind == "checking"
            and t.amount < 0
            and t.removed_at is None
            and t.internal_kind != "transfer"
            and t.id not in pagos
            and t.date.replace(day=1) == mes
        ),
        ZERO,
    )
    extrato = sum((c.total for c in conciliacao), ZERO) + debitos
    return MonthReport(gasto, taxa, conciliacao, MonthCheck(gasto, extrato, gasto - extrato))
