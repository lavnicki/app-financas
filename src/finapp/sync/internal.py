"""Etapa da rodada para movimentações internas (A-T13i; R4, R8, NF9, ADR-06).

Roda uma vez por usuário, depois de gravar as transações e as faturas de todas as conexões.
O resultado equivale a `rules.internal.detect` sobre o conjunto ativo atual: o pareamento não
depende da janela da rodada. Marca automática que não volta é limpa (inclusive na estornada),
e marca `user` nunca muda (`set_internal` a protege).
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from finapp.db.repos import accounts, transactions
from finapp.rules.internal import BillView, TxView, detect


def _bills(conn: Any, contas: list[accounts.AccountView]) -> list[BillView]:
    """Faturas dos cartões com vencimento e total; a reservada por `ensure_bill` fica fora."""
    return [
        BillView(b.id, b.account_id, b.due_date, b.total_amount)
        for a in contas
        if a.kind == "credit_card"
        for b in accounts.list_bills(conn, a.id)
        if b.due_date is not None and b.total_amount is not None
    ]


def sync_internal(conn: Any) -> int:
    """Grava as marcas de `detect` e limpa as automáticas que não voltaram; devolve as gravadas."""
    contas = accounts.list_accounts(conn)
    tipos = {a.id: a.kind for a in contas}
    txs = [
        TxView(
            t.id,
            t.account_id,
            tipos[t.account_id],
            t.date,
            t.amount,
            t.provider_category,
            t.internal_kind,
            t.internal_source,
        )
        for t in transactions.list_active_from(conn, date.min)
    ]
    marcas = detect(txs, _bills(conn, contas))
    for m in marcas:
        par = UUID(m.pair_id) if m.pair_id is not None else None
        transactions.set_internal(conn, m.tx_id, m.kind, "auto", par)
    for tx_id in transactions.auto_internal_ids(conn) - {m.tx_id for m in marcas}:
        transactions.set_internal(conn, tx_id, None, "auto", None)
    return len(marcas)
