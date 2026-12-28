"""Parcelas de cartão a pagar e próxima fatura (A-T34; R12, R14). Puro: sem I/O nem relógio.

Regras em `design.md`, "Installments still to pay and next card bill": valem se o banco
lista as parcelas futuras (pendentes) ou só as já lançadas, e a `date` do
lançamento não decide o mês da parcela.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

CENTAVO = Decimal("0.01")
FECHA_ANTES = timedelta(days=10)  # do vencimento, quando o banco não informa o fechamento


@dataclass(frozen=True)
class Parcel:
    """Uma parcela que o banco listou, de um só cartão; `amount` positivo."""

    merchant: str
    day: date
    amount: Decimal
    no: int
    total: int
    bill_due: date | None
    id: UUID | None = None  # finds the posting again; the grouping does not read it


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


@dataclass(frozen=True)
class Bill:
    due: date
    close: date | None
    total: Decimal | None


@dataclass(frozen=True)
class NextBill:
    """A próxima fatura em aberto. `due` nulo: ainda não listada; `rest` nulo: valor a estimar."""

    month: date
    open_month: date  # mês de um lançamento ainda sem fatura
    due: date | None
    rest: Decimal | None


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


def _queue(bills: Iterable[Bill], today: date) -> list[Bill]:
    """A última fatura vencida e as que vencem em ou depois de hoje, em ordem."""
    ordem = sorted(bills, key=lambda b: b.due)
    return [b for b in ordem if b.due < today][-1:] + [b for b in ordem if b.due >= today]


def credits_since(bills: Iterable[Bill], today: date) -> date | None:
    """Data a partir da qual os pagamentos no cartão contam; `None` sem fatura a abater."""
    fila = _queue(bills, today)
    if not fila or fila[-1].due < today:
        return None
    return fila[0].close or fila[0].due - FECHA_ANTES


def next_bill(
    bills: Iterable[Bill], credits: Iterable[tuple[date, Decimal]], today: date
) -> NextBill:
    """Pula as já pagas. `credits`: (data, valor) dos pagamentos efetivados no cartão; os de até
    hoje abatem a última vencida e as seguintes, em ordem. Na dúvida, a fatura fica em aberto."""
    fila = _queue(bills, today)
    mes, aberta = bill_months([b.due for b in fila], today)
    desde = credits_since(fila, today)
    if desde is None:
        return NextBill(mes, aberta, None, None)
    pago = sum((v for d, v in credits if desde <= d <= today), Decimal(0))
    for b in fila:
        abate = Decimal(0) if b.total is None else min(pago, max(b.total, Decimal(0)))
        pago = Decimal(0) if b.total is None else pago - abate  # sem total: não sobra crédito
        resto = None if b.total is None else b.total - abate
        if b.due >= today and (resto is None or resto > 0):
            return NextBill(add_months(b.due, 0), aberta, b.due, resto)
    return NextBill(aberta, aberta, None, None)


def bill_amount(
    balance: Decimal, proxima: NextBill, compras: Sequence[Commitment]
) -> tuple[Decimal, bool]:
    """(valor da próxima fatura, se é estimado), sem passar da dívida do cartão."""
    divida = max(balance, Decimal(0))
    if proxima.rest is not None:
        return min(proxima.rest, divida), False
    depois = sum((v for m, v in by_month(compras).items() if m > proxima.month), Decimal(0))
    return divida - depois if depois <= divida else divida, True


def _start(day: date, no: int) -> date:
    """Month of the 1st installment, if they were all one month apart."""
    return add_months(day, 1 - no)


def _link(purchase: list[Parcel], p: Parcel) -> int | None:
    """What links `p` to the purchase, from 1 (strongest) to 3; `None`: it cannot be of it."""
    first = purchase[0]
    if (first.merchant, first.total) != (p.merchant, p.total):
        return None
    if abs(first.amount - p.amount) > CENTAVO * p.total:
        return None
    gaps = [abs(_months(_start(q.day, q.no), _start(p.day, p.no))) for q in purchase]
    due = p.bill_due
    bills = [
        abs(_months(_start(q.bill_due, q.no), _start(due, p.no)))
        for q in purchase
        if q.bill_due is not None and due is not None
    ]
    if 0 in bills:
        return 1
    if first.day == p.day or 0 in (gaps[0], gaps[-1]):
        return 2
    return 3 if min(gaps + bills) <= 1 else None


def _distance(a: Parcel, b: Parcel) -> tuple[bool, Decimal, int]:
    """Quão longe `b` está da compra de `a`: calendário das faturas, valor e dia do mês."""
    fora = (
        a.bill_due is not None
        and b.bill_due is not None
        and _start(a.bill_due, a.no) != _start(b.bill_due, b.no)
    )
    return fora, abs(a.amount - b.amount), abs(a.day.day - b.day.day)


def _match(
    i: int, links: list[dict[int, tuple[Any, ...]]], owner: dict[int, int], seen: set[int]
) -> bool:
    """Puts installment `i` in the closest free purchase; with none free, moves the one that takes
    the place to another purchase, so that none is left out for nothing."""
    for n in sorted(links[i], key=lambda n: (n in owner, links[i][n])):
        if n not in seen:
            seen.add(n)
            if n not in owner or _match(owner[n], links, owner, seen):
                owner[n] = i
                return True
    return False


def purchases(parcels: Iterable[Parcel]) -> list[list[Parcel]]:
    """One card's installments by purchase, in order of number. A repeated number is another equal
    purchase. The weaker links only place what the stronger ones left out; one placed by the bill
    never gives its place for a weaker link."""
    grupos: list[list[Parcel]] = []
    ordem = sorted(
        parcels,
        key=lambda p: (p.no, p.bill_due is None, p.day, p.amount, p.bill_due or date.max),
    )
    for no in sorted({p.no for p in ordem}):
        nivel, dono = [p for p in ordem if p.no == no], dict[int, int]()
        todos = [
            {n: (k, *_distance(g[0], p)) for n, g in enumerate(grupos) if (k := _link(g, p))}
            for p in nivel
        ]
        for fraco in (1, 2, 3):
            fixas = {i for n, i in dono.items() if todos[i][n][0] == 1}
            links = [
                {n: d for n, d in t.items() if d[0] <= (1 if i in fixas else fraco)}
                for i, t in enumerate(todos)
            ]
            for i in range(len(nivel)):
                if i not in dono.values():
                    _match(i, links, dono, set())
        novas = [[p] for i, p in enumerate(nivel) if i not in dono.values()]
        for n, i in dono.items():
            grupos[n].append(nivel[i])
        grupos += novas
    return grupos


def commitments(parcels: Iterable[Parcel], next_month: date, open_month: date) -> list[Commitment]:
    """Compras com parcelas a pagar; as que mais demoram a terminar vêm primeiro."""
    saida = []
    for g in purchases(parcels):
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
