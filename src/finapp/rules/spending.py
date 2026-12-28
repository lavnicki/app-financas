"""Gastos por categoria (R13). Puro: sem I/O nem relógio; o mês entra como parâmetro.

Só conta saída (`amount < 0`), sem movimentação interna e sem transação removida: pagamento de
fatura, transferência própria e estorno (valor positivo) ficam fora do total.
"""

from __future__ import annotations

import datetime as dt
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from finapp.rules.internal import BILL_PAYMENT_CATEGORIES


@dataclass(frozen=True)
class SpendTx:
    category_id: UUID | None
    amount: Decimal
    date: dt.date
    competence_month: dt.date | None
    internal_kind: str | None
    removed_at: dt.datetime | None


@dataclass(frozen=True)
class CategoryTotal:
    category_id: UUID | None
    total: Decimal  # gasto positivo
    count: int


@dataclass(frozen=True)
class Delta:
    category_id: UUID | None
    a: Decimal
    b: Decimal
    change: Decimal  # b - a
    pct: Decimal | None  # None quando a == 0


def month_of(tx: SpendTx) -> dt.date:
    """Mês de competência; sem competência (conta corrente), o mês da data."""
    return tx.competence_month or tx.date.replace(day=1)


def counts(tx: SpendTx, month: dt.date) -> bool:
    return (
        tx.amount < 0
        and tx.internal_kind is None
        and tx.removed_at is None
        and month_of(tx) == month.replace(day=1)
    )


def by_category(txs: Iterable[SpendTx], month: dt.date) -> list[CategoryTotal]:
    """Totais do mês por categoria, do maior gasto para o menor."""
    acc: dict[UUID | None, tuple[Decimal, int]] = {}
    for tx in txs:
        if counts(tx, month):
            total, n = acc.get(tx.category_id, (Decimal(0), 0))
            acc[tx.category_id] = (total - tx.amount, n + 1)
    rows = [CategoryTotal(c, t, n) for c, (t, n) in acc.items()]
    return sorted(rows, key=lambda r: (-r.total, str(r.category_id)))


def by_day(txs: Iterable[SpendTx], month: dt.date) -> list[Decimal]:
    """Spending of each day of the month by purchase date (day 1 is index 0).

    It does not use the competence month: a card's is the month its bill is due and would pile the
    previous month's purchases on day 1. The sum only differs from `by_category`'s total when that
    one receives the competence month; the screens do not pass it (A-T32f).
    """
    inicio = month.replace(day=1)
    dias = [Decimal(0)] * monthrange(inicio.year, inicio.month)[1]
    for tx in txs:
        gasto = tx.amount < 0 and tx.internal_kind is None and tx.removed_at is None
        if gasto and tx.date.replace(day=1) == inicio:
            dias[tx.date.day - 1] -= tx.amount
    return dias


def compare(a: Iterable[CategoryTotal], b: Iterable[CategoryTotal]) -> list[Delta]:
    """Variação de `a` para `b` por categoria; categoria ausente num mês vale 0."""
    ta = {r.category_id: r.total for r in a}
    tb = {r.category_id: r.total for r in b}
    out = []
    for cat in ta.keys() | tb.keys():
        va, vb = ta.get(cat, Decimal(0)), tb.get(cat, Decimal(0))
        pct = (vb - va) / va * 100 if va else None
        out.append(Delta(cat, va, vb, vb - va, pct))
    return sorted(out, key=lambda d: (-max(d.a, d.b), str(d.category_id)))


def is_internal_candidate(provider_category: str | None) -> bool:
    """Categoria do provedor de pagamento de fatura ou de transferência própria (R8)."""
    nome = (provider_category or "").casefold()
    return provider_category in BILL_PAYMENT_CATEGORIES or (
        "transfer" in nome and not nome.startswith("third-party")
    )
