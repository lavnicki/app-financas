"""Parcelas de cartão a pagar (A-T34; R12). Puro: sem I/O nem relógio.

Regras em `design.md`, "Parcelas a pagar e próxima fatura": valem se o banco lista as parcelas
futuras (pendentes) ou só as já lançadas, e a `date` do lançamento não decide o mês da parcela.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

CENTAVO = Decimal("0.01")


@dataclass(frozen=True)
class Parcel:
    """Uma parcela que o banco listou, de um só cartão; `amount` positivo."""

    merchant: str
    day: date
    amount: Decimal
    no: int
    total: int
    bill_due: date | None


@dataclass(frozen=True)
class Commitment:
    """Uma compra com parcelas a pagar, da próxima fatura em diante."""

    name: str
    amount: Decimal
    next_no: int
    total: int
    first_month: date  # o mês da parcela `next_no`

    @property
    def left(self) -> int:
        return self.total - self.next_no + 1

    @property
    def due(self) -> Decimal:
        return self.amount * self.left

    @property
    def last_month(self) -> date:
        return add_months(self.first_month, self.left - 1)


def add_months(month: date, n: int) -> date:
    ano, mes = divmod(month.year * 12 + month.month - 1 + n, 12)
    return date(ano, mes + 1, 1)


def _months(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def bill_months(due_dates: Iterable[date], today: date) -> tuple[date, date]:
    """(mês da próxima fatura, mês de um lançamento ainda sem fatura) do cartão."""
    datas = sorted(due_dates)
    if futuras := [d for d in datas if d >= today]:
        return add_months(futuras[0], 0), add_months(futuras[-1], 1)
    if not datas:
        return (mes := add_months(today, 1)), mes
    ultimo_dia = calendar.monthrange(today.year, today.month)[1]
    venceu = min(datas[-1].day, ultimo_dia) < today.day
    return (mes := add_months(today, 1 if venceu else 0)), mes


def _same_purchase(a: Parcel, b: Parcel) -> bool:
    return (
        (a.merchant, a.total) == (b.merchant, b.total)
        and abs(a.amount - b.amount) <= CENTAVO * a.total
        and (a.day == b.day or add_months(a.day, 1 - a.no) == add_months(b.day, 1 - b.no))
    )


def _distance(a: Parcel, b: Parcel) -> tuple[bool, Decimal, int]:
    """Quão longe `b` está da compra de `a`: calendário das faturas, valor e dia do mês."""
    fora = (
        a.bill_due is not None
        and b.bill_due is not None
        and add_months(a.bill_due, 1 - a.no) != add_months(b.bill_due, 1 - b.no)
    )
    return fora, abs(a.amount - b.amount), abs(a.day.day - b.day.day)


def _match(
    i: int, parcels: list[Parcel], groups: list[list[Parcel]], owner: dict[int, int], seen: set[int]
) -> bool:
    """Põe a parcela `i` na compra compatível mais próxima que esteja livre; sem nenhuma, muda de
    compra a que ocupa o lugar, para nenhuma ficar de fora à toa. A comparação é sempre com a 1ª
    parcela da compra: assim, cada número se resolve sem depender dos outros."""
    cabem = [n for n, g in enumerate(groups) if _same_purchase(g[0], parcels[i])]
    cabem.sort(key=lambda n: (n in owner, _distance(groups[n][0], parcels[i])))
    for n in cabem:
        if n not in seen:
            seen.add(n)
            if n not in owner or _match(owner[n], parcels, groups, owner, seen):
                owner[n] = i
                return True
    return False


def _group(parcels: Iterable[Parcel]) -> list[list[Parcel]]:
    """Compras: número repetido é outra compra igual. As já em fatura escolhem primeiro."""
    grupos: list[list[Parcel]] = []
    ordem = sorted(parcels, key=lambda p: (p.no, p.bill_due is None, p.day, p.amount))
    for no in sorted({p.no for p in ordem}):
        nivel, dono = [p for p in ordem if p.no == no], dict[int, int]()
        novas = [[p] for i, p in enumerate(nivel) if not _match(i, nivel, grupos, dono, set())]
        for n, i in dono.items():
            grupos[n].append(nivel[i])
        grupos += novas
    return grupos


def commitments(parcels: Iterable[Parcel], next_month: date, open_month: date) -> list[Commitment]:
    """Compras com parcelas a pagar; as que mais demoram a terminar vêm primeiro."""
    saida = []
    for g in _group(parcels):
        ancora, mes = g[0], open_month
        for p in g:  # a de maior número já em fatura
            if p.bill_due is not None:
                ancora, mes = p, add_months(p.bill_due, 0)
        if mes < add_months(next_month, -1):
            continue  # a seguinte já deveria estar numa fatura: cancelada ou incompleta
        no = max(1, ancora.no + _months(mes, next_month))
        if no <= ancora.total:
            primeiro = add_months(mes, no - ancora.no)
            saida.append(Commitment(ancora.merchant, ancora.amount, no, ancora.total, primeiro))
    return sorted(saida, key=lambda c: (c.last_month, c.due, c.name), reverse=True)


def by_month(compras: Sequence[Commitment]) -> dict[date, Decimal]:
    """Soma das parcelas de cada mês, do primeiro ao último, sem pular meses vazios."""
    if not compras:
        return {}
    inicio = min(c.first_month for c in compras)
    fim = max(c.last_month for c in compras)
    meses = [add_months(inicio, i) for i in range(_months(inicio, fim) + 1)]
    return {
        m: sum((c.amount for c in compras if c.first_month <= m <= c.last_month), Decimal(0))
        for m in meses
    }
