"""Parcelas e mês de competência (A-T10; R9, R12, ADR-07). Puro: sem I/O nem relógio.

- `competence_month`: cartão vai para o mês do vencimento da fatura; conta corrente, para o mês da
  transação. Sem a fatura, o cartão é estimado pelo dia de fechamento (decisão registrada na issue
  da A-T10): fecha no mês da compra se o dia da compra for <= `card_close_day`, senão no seguinte, e
  vence no mês seguinte ao do fechamento. `bill_due` sempre prevalece sobre a estimativa.
- `expected_due`: due date estimated from a known bill, passed on as `bill_due` while the purchase
  has no bill of its own (A-T35).
- `spending_dates`: the day on which each installment counts on the screens, one per month from the
  purchase on, whatever date the bank gives it (A-T38).
- `purchase_key`: agrupa as parcelas de uma compra (sha256 truncado). The run gives all of a
  purchase the key of its lowest-numbered installment (A-T39). A data estimada da 1ª parcela
  tem o dia limitado a 28, para que 31/01 e 28/02 da mesma compra caiam na mesma chave.
- `project_future`: parcelas futuras projetadas por mês; não são gravadas (ADR-07). As compras de
  uma chave têm o mesmo calendário; uma chave com parcelas de mesmo número é ambígua (várias
  compras) e projeta uma vez por compra.
"""

from __future__ import annotations

import calendar
import hashlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from finapp.rules.commitments import FECHA_ANTES, Parcel, purchases

CENTAVOS = Decimal("0.01")
TAMANHO_CHAVE = 32
DIA_MAXIMO_DA_CHAVE = 28


@dataclass(frozen=True)
class InstallmentRef:
    """Uma parcela já lançada de uma compra parcelada."""

    purchase_key: str
    competence_month: date
    amount: Decimal
    installment_no: int
    installment_total: int


def _inicio(d: date) -> date:
    return d.replace(day=1)


def _soma_meses(d: date, meses: int) -> date:
    """`d` deslocada de `meses`, com o dia limitado ao último dia do mês de destino."""
    indice = d.year * 12 + (d.month - 1) + meses
    ano, mes = divmod(indice, 12)
    ultimo = calendar.monthrange(ano, mes + 1)[1]
    return date(ano, mes + 1, min(d.day, ultimo))


def _valida_parcela(installment_no: int, installment_total: int) -> None:
    if not 1 <= installment_no <= installment_total:
        raise ValueError("parcela fora do intervalo 1..total")


def competence_month(
    kind: Literal["checking", "credit_card"],
    tx_date: date,
    bill_due: date | None,
    card_close_day: int | None,
) -> date:
    """Mês de competência (dia 1). Ver a regra de estimativa no docstring do módulo."""
    if kind == "checking":
        return _inicio(tx_date)
    if kind != "credit_card":
        raise ValueError("tipo de conta sem competência")
    if bill_due is not None:
        return _inicio(bill_due)
    if card_close_day is None:
        return _inicio(tx_date)
    if not 1 <= card_close_day <= 31:
        raise ValueError("dia de fechamento fora de 1..31")
    fechamento_no_mes = min(card_close_day, calendar.monthrange(tx_date.year, tx_date.month)[1])
    mes_fechamento = _inicio(tx_date)
    if tx_date.day > fechamento_no_mes:
        mes_fechamento = _soma_meses(mes_fechamento, 1)
    return _soma_meses(mes_fechamento, 1)


def expected_due(tx_date: date, ref_due: date, ref_close: date | None) -> date:
    """Due date of the bill that will charge the purchase: the reference bill's, shifted by whole
    months to the first one that closes on or after `tx_date`."""
    lag = FECHA_ANTES if ref_close is None or ref_close > ref_due else ref_due - ref_close
    # Due the month before the purchase is always too early: from there, the first in time.
    shift = (tx_date.year - ref_due.year) * 12 + tx_date.month - ref_due.month - 1
    while _soma_meses(ref_due, shift) - lag < tx_date:
        shift += 1
    return _soma_meses(ref_due, shift)


def spending_dates(parcels: Iterable[Parcel]) -> dict[UUID, date]:
    """One card's installments, by `Parcel.id`: the date of the purchase's first one in the list,
    plus one month for each number after it."""
    return {
        p.id: _soma_meses(g[0].day, p.no - g[0].no)
        for g in purchases(parcels)
        for p in g
        if p.id is not None
    }


def purchase_key(
    account_id: str,
    merchant_norm: str,
    installment_amount: Decimal,
    installment_total: int,
    installment_no: int,
    tx_date: date,
) -> str:
    """Chave da compra: hash de conta, loja, valor, total e data estimada da 1ª parcela."""
    _valida_parcela(installment_no, installment_total)
    deslocada = _soma_meses(tx_date, -(installment_no - 1))
    primeira = deslocada.replace(day=min(deslocada.day, DIA_MAXIMO_DA_CHAVE))
    valor = installment_amount.quantize(CENTAVOS)
    texto = "\x1f".join(
        [account_id, merchant_norm, str(valor), str(installment_total), primeira.isoformat()]
    )
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:TAMANHO_CHAVE]


def project_future(
    installments: Iterable[InstallmentRef], from_month: date, months: int
) -> dict[date, Decimal]:
    """Soma das parcelas ainda não lançadas por mês, de `from_month` até `months` meses.

    Por `purchase_key`: `m` = maior quantidade de parcelas com o mesmo número (compras na chave),
    `N` = maior número lançado e `c` = maior competência entre as parcelas `N`. Cada parcela
    `k` > `N` soma `m` * valor em `c` + (`k` - `N`) meses. Não depende da ordem da entrada.
    Devolve todos os meses da janela, com 0 onde não há parcela.
    """
    if from_month.day != 1:
        raise ValueError("from_month precisa ser o dia 1")
    if months < 0:
        raise ValueError("months negativo")
    por_chave: dict[str, list[InstallmentRef]] = {}
    for ref in installments:
        _valida_parcela(ref.installment_no, ref.installment_total)
        por_chave.setdefault(ref.purchase_key, []).append(ref)
    janela = [_soma_meses(from_month, i) for i in range(months)]
    total = {mes: Decimal("0") for mes in janela}
    for refs in por_chave.values():
        compras = max(Counter(r.installment_no for r in refs).values())
        maior = max(r.installment_no for r in refs)
        ultimas = [r for r in refs if r.installment_no == maior]
        base = max(_inicio(r.competence_month) for r in ultimas)
        valor = min(r.amount for r in ultimas)
        parcelas = max(r.installment_total for r in ultimas)
        for k in range(1, parcelas - maior + 1):
            mes = _soma_meses(base, k)
            if mes in total:
                total[mes] += compras * valor
    return total
