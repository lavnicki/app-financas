"""Movimentações internas (A-T11; R8, NF9, ADR-06). Puro: sem I/O nem relógio.

- **Pagamento de fatura:** saída da conta corrente com |valor| igual ao total de uma fatura e data
  entre `due_date - 10` e `due_date + 3`, **ou** categoria do provedor em
  `BILL_PAYMENT_CATEGORIES` (pagamento parcial ou rotativo). O lado do cartão (o crédito de
  "pagamento recebido") segue a mesma regra, com a fatura do próprio cartão.
- **Transferência:** valor oposto exato, contas diferentes, até 3 dias. Cada transação entra em no
  máximo um par: vence o par de menor distância de datas; no empate, o de menor id (débito, depois
  crédito).
- **Transferência para si mesmo (A-T33):** em conta corrente, categoria do provedor em
  `SELF_TRANSFER_CATEGORIES`; sem par, porque a outra conta pode não estar conectada.
- Transação com `internal_source == "user"` nunca recebe marca nem serve de par: desfazer é
  definitivo (ADR-06).

Sinal: negativo é saída em todos os tipos de conta (o adapter já normalizou).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

InternalKind = Literal["bill_payment", "transfer"]

BILL_PAYMENT_CATEGORIES: tuple[str, ...] = ("Credit card payment",)  # ajustada na A-T8
SELF_TRANSFER_CATEGORIES: tuple[str, ...] = (
    "Same person transfer",
    "Same person transfer - Cash",
    "Same person transfer - PIX",
    "Same person transfer - TED",
)
DIAS_ANTES_DO_VENCIMENTO = 10
DIAS_DEPOIS_DO_VENCIMENTO = 3
DIAS_TRANSFERENCIA = 3


@dataclass(frozen=True)
class TxView:
    id: UUID
    account_id: UUID
    account_kind: Literal["checking", "credit_card", "loan"]
    date: date
    amount: Decimal
    provider_category: str | None
    internal_kind: InternalKind | None
    internal_source: Literal["auto", "user"] | None


@dataclass(frozen=True)
class BillView:
    id: UUID
    account_id: UUID
    due_date: date
    total: Decimal


@dataclass(frozen=True)
class InternalMark:
    tx_id: UUID
    kind: InternalKind
    pair_id: str | None  # id (texto) da outra ponta da transferência; `None` na fatura ou sem par


def _na_janela(d: date, bill: BillView) -> bool:
    inicio = bill.due_date - timedelta(days=DIAS_ANTES_DO_VENCIMENTO)
    return inicio <= d <= bill.due_date + timedelta(days=DIAS_DEPOIS_DO_VENCIMENTO)


def _paga_fatura(tx: TxView, bills: list[BillView]) -> bool:
    if tx.account_kind == "checking" and tx.amount < 0:
        candidatas = bills  # a fatura de qualquer cartão do usuário
    elif tx.account_kind == "credit_card" and tx.amount > 0:
        candidatas = [b for b in bills if b.account_id == tx.account_id]
    else:
        return False
    if tx.provider_category in BILL_PAYMENT_CATEGORIES:
        return True
    valor = abs(tx.amount)
    return any(b.total > 0 and b.total == valor and _na_janela(tx.date, b) for b in candidatas)


def _transferencias(txs: list[TxView]) -> list[InternalMark]:
    debitos = [t for t in txs if t.amount < 0]
    creditos = [t for t in txs if t.amount > 0]
    pares = sorted(
        (abs((d.date - c.date).days), d.id, c.id, d, c)
        for d in debitos
        for c in creditos
        if c.amount == -d.amount
        and c.account_id != d.account_id
        and abs((d.date - c.date).days) <= DIAS_TRANSFERENCIA
    )
    usados: set[UUID] = set()
    marcas: list[InternalMark] = []
    for _, _, _, d, c in pares:
        if d.id in usados or c.id in usados:
            continue
        usados |= {d.id, c.id}
        marcas.append(InternalMark(d.id, "transfer", str(c.id)))
        marcas.append(InternalMark(c.id, "transfer", str(d.id)))
    return marcas


def detect(txs: list[TxView], bills: list[BillView]) -> list[InternalMark]:
    """Marcas automáticas da rodada. Transação sem marca não é interna.

    `txs` e `bills` devem pertencer a um único usuário: as entradas não carregam `user_id`, então
    um lote misto poderia casar o débito de uma pessoa com a fatura (ou o crédito) de outra. O
    chamador monta as duas listas dentro da sessão do mesmo usuário (`user_session`).
    """
    livres = [t for t in txs if t.internal_source != "user"]
    faturas = [InternalMark(t.id, "bill_payment", None) for t in livres if _paga_fatura(t, bills)]
    pagas = {m.tx_id for m in faturas}
    pares = _transferencias([t for t in livres if t.id not in pagas])
    marcadas = pagas | {m.tx_id for m in pares}
    proprias = [
        InternalMark(t.id, "transfer", None)
        for t in livres
        if t.id not in marcadas
        and t.account_kind == "checking"
        and t.provider_category in SELF_TRANSFER_CATEGORIES
    ]
    return faturas + pares + proprias
