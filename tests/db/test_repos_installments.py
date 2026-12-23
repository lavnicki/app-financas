"""A-T34a: parcelas de cartão do usuário, com o RLS ligado (R12)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg

from finapp.db.repos import accounts, connections, transactions
from finapp.db.repos.transactions import TxIn

A = uuid.UUID("00000000-0000-4000-8000-0000000000a6")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b6")


def test_so_parcelas_de_cartao_ativas_do_usuario(
    conn: psycopg.Connection, as_app: Callable[[uuid.UUID | None], None]
) -> None:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )
    ids: dict[str, uuid.UUID] = {}

    def tx(conta: uuid.UUID, pid: str, valor: int = -10, **parcela: Any) -> None:
        dados = {
            "provider_tx_id": pid, "date": "2026-11-05", "amount": valor, "description": "LOJA",
            "provider_category": None, "status": "pending", "installment_no": 2,
            "installment_total": 3,
        }  # fmt: skip
        entrada = TxIn.model_validate(dados | parcela)
        ids[pid] = transactions.upsert_transaction(conn, conta, entrada).id

    for dono in (B, A):
        as_app(dono)
        c = connections.upsert_connection(conn, f"item-{dono}", None, "UPDATED").id
        cartao, corrente = (
            accounts.upsert_account(conn, c, f"{dono}-{k}", k, None, None, None, None).id  # type: ignore[arg-type]
            for k in ("credit_card", "checking")
        )
        tx(cartao, f"{dono}-ok")
    tx(corrente, "corrente")
    tx(cartao, "estorno", valor=10)
    tx(cartao, "a-vista", installment_no=None, installment_total=None)
    tx(cartao, "uma-vez", installment_no=1, installment_total=1)
    tx(cartao, "removida")
    tx(cartao, "interna")
    transactions.mark_removed(conn, cartao, {"removida"})
    transactions.set_internal(conn, ids["interna"], "transfer", "auto", None)
    assert [t.provider_tx_id for t in transactions.list_installments(conn)] == [f"{A}-ok"]
