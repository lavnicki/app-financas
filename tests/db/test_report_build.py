"""A-T21b: `build_report` lê pelos repositórios, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import psycopg

from finapp.db.repos import accounts, connections
from finapp.db.repos import transactions as txs
from finapp.db.repos.transactions import TxIn
from finapp.web.routes.report import build_report

A = uuid.UUID("00000000-0000-4000-8000-0000000000a5")
NOV = date(2026, 11, 1)


def _linha(
    conn: psycopg.Connection, conta: uuid.UUID, pid: str, dia: date, valor: str, bill: uuid.UUID
) -> None:
    tx = TxIn(
        provider_tx_id=pid, date=dia, amount=Decimal(valor), description="COMPRA",
        provider_category=None, status="posted", bill_id=bill,
    )  # fmt: skip
    novo = txs.upsert_transaction(conn, conta, tx)
    assert txs.set_derived(conn, novo.id, None, NOV, None)


def test_build_report_com_dados_semeados_e_rls(
    conn: psycopg.Connection, as_app: Callable[[uuid.UUID | None], None]
) -> None:
    conn.execute("insert into users (id, email) values (%s, 'a@example.com')", (A,))
    as_app(A)
    c = connections.upsert_connection(conn, "item-a", None, "UPDATED")
    cartao = accounts.upsert_account(conn, c.id, "cartao", "credit_card", None, None, None, None)
    ok = accounts.upsert_bill(conn, cartao.id, "f-ok", None, date(2026, 11, 10), Decimal("1000"))
    falta = accounts.upsert_bill(
        conn, cartao.id, "f-falta", None, date(2026, 11, 10), Decimal("1500")
    )
    _linha(conn, cartao.id, "t1", date(2026, 11, 2), "-1000", ok.id)
    _linha(conn, cartao.id, "t2", date(2026, 11, 3), "-1234.56", falta.id)

    rep = build_report(conn, NOV)
    assert rep.total_spent == Decimal("2234.56")
    assert {c.bill_id: c.diff for c in rep.reconciliation} == {
        ok.id: 0,
        falta.id: Decimal("265.44"),
    }
    assert (rep.m2.statement_side, rep.m2.diff) == (Decimal(2500), Decimal("-265.44"))
