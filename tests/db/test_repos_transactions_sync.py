"""A-T13q: consultas de transações para a rodada, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from finapp.db.repos import accounts, connections
from finapp.db.repos import transactions as txs
from finapp.db.repos.transactions import TxIn

A = uuid.UUID("00000000-0000-4000-8000-0000000000a5")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b5")

AsApp = Callable[[uuid.UUID | None], None]


def _tx(pid: str, **muda: object) -> TxIn:
    base: dict[str, object] = {
        "provider_tx_id": pid,
        "date": date(2026, 11, 28),
        "amount": Decimal("-50.00"),
        "description": "PADARIA EXEMPLO",
        "provider_category": "Food",
        "status": "posted",
    }
    return TxIn.model_validate(base | muda)


def _conta(conn: psycopg.Connection, item: str) -> uuid.UUID:
    c = connections.upsert_connection(conn, item, None, "UPDATED")
    return accounts.upsert_account(conn, c.id, item, "credit_card", None, None, None, None).id


@pytest.fixture
def conta(conn: psycopg.Connection, as_app: AsApp) -> uuid.UUID:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )
    as_app(A)
    return _conta(conn, "item-a")


def test_has_any_transaction_inclui_estornada(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    vazia = _conta(conn, "item-vazia")
    assert not txs.has_any_transaction(conn, vazia)
    txs.upsert_transaction(conn, conta, _tx("t1"))
    txs.mark_removed(conn, conta, {"t1"})
    assert txs.has_any_transaction(conn, conta)
    assert not txs.has_any_transaction(conn, vazia)


def test_oldest_active_pending_date(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    assert txs.oldest_active_pending_date(conn, conta) is None
    txs.upsert_transaction(conn, conta, _tx("p0", date=date(2026, 10, 1), status="pending"))
    txs.upsert_transaction(conn, conta, _tx("p1", date=date(2026, 11, 5), status="pending"))
    txs.upsert_transaction(conn, conta, _tx("p2", date=date(2026, 11, 20), status="pending"))
    txs.upsert_transaction(conn, conta, _tx("x", date=date(2026, 9, 1), status="posted"))
    assert txs.oldest_active_pending_date(conn, conta) == date(2026, 10, 1)
    txs.mark_removed(conn, conta, {"p0"})
    assert txs.oldest_active_pending_date(conn, conta) == date(2026, 11, 5)
    txs.upsert_transaction(conn, conta, _tx("p1", date=date(2026, 11, 5), status="posted"))
    assert txs.oldest_active_pending_date(conn, conta) == date(2026, 11, 20)
    txs.upsert_transaction(conn, conta, _tx("p2", date=date(2026, 11, 20), status="posted"))
    assert txs.oldest_active_pending_date(conn, conta) is None


def test_list_active_from(conn: psycopg.Connection, conta: uuid.UUID, as_app: AsApp) -> None:
    outra = _conta(conn, "item-a2")
    txs.upsert_transaction(conn, conta, _tx("vespera", date=date(2026, 11, 9)))
    dia = txs.upsert_transaction(conn, conta, _tx("dia", date=date(2026, 11, 10)))
    txs.upsert_transaction(conn, conta, _tx("estorno", date=date(2026, 11, 12)))
    txs.mark_removed(conn, conta, {"estorno"})
    outra_tx = txs.upsert_transaction(conn, outra, _tx("o1", date=date(2026, 11, 15)))
    got = txs.list_active_from(conn, date(2026, 11, 10))
    assert [t.id for t in got] == [dia.id, outra_tx.id]
    as_app(B)
    assert txs.list_active_from(conn, date(2026, 1, 1)) == []
    do_b = txs.upsert_transaction(conn, _conta(conn, "item-b"), _tx("b1", date=date(2026, 11, 20)))
    assert [t.id for t in txs.list_active_from(conn, date(2026, 1, 1))] == [do_b.id]
    as_app(A)  # A não vê a de B
    assert do_b.id not in {t.id for t in txs.list_active_from(conn, date(2026, 1, 1))}


def test_auto_internal_ids(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    auto = txs.upsert_transaction(conn, conta, _tx("a")).id
    estornada = txs.upsert_transaction(conn, conta, _tx("e")).id
    usuario = txs.upsert_transaction(conn, conta, _tx("u")).id
    txs.upsert_transaction(conn, conta, _tx("sem"))
    assert txs.set_internal(conn, auto, "transfer", "auto", usuario)
    assert txs.set_internal(conn, estornada, "bill_payment", "auto", None)
    assert txs.set_internal(conn, usuario, "transfer", "user", None)
    limpa = txs.upsert_transaction(conn, conta, _tx("l")).id
    assert txs.set_internal(conn, limpa, "transfer", "auto", None)
    assert txs.set_internal(conn, limpa, None, "auto", None)  # origem `auto` com a marca limpa
    txs.mark_removed(conn, conta, {"e"})
    assert txs.auto_internal_ids(conn) == {auto, estornada}
