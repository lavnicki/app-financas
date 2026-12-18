"""A-T21b: `build_report` lê pelos repositórios em `user_session`, com o RLS ligado (#182)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.db.repos import accounts, connections
from finapp.db.repos import transactions as txs
from finapp.db.repos.transactions import TxIn
from finapp.web.routes.report import build_report

A = uuid.UUID("00000000-0000-4000-8000-0000000000a5")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b5")
NOV, JAN = date(2026, 11, 1), date(2027, 1, 1)
VENC = date(2026, 11, 10)


def _tx(
    conn: psycopg.Connection,
    conta: uuid.UUID,
    pid: str,
    dia: date,
    valor: str,
    competencia: date | None = None,
    **kw: object,
) -> None:
    base: dict[str, object] = {
        "provider_tx_id": pid, "date": dia, "amount": Decimal(valor), "description": "X",
        "provider_category": None, "status": "posted",
    }  # fmt: skip
    novo = txs.upsert_transaction(conn, conta, TxIn.model_validate(base | kw))
    assert txs.set_derived(conn, novo.id, None, competencia, None)


def _fatura(conn: psycopg.Connection, conta: uuid.UUID, pid: str, total: str) -> uuid.UUID:
    return accounts.upsert_bill(conn, conta, pid, None, VENC, Decimal(total)).id


def _semeia(conn: psycopg.Connection, uid: uuid.UUID, nome: str) -> tuple[uuid.UUID, ...]:
    conn.execute("insert into users (id, email) values (%s, %s)", (uid, f"{nome}@example.com"))
    conn.execute("select set_config('app.user_id', %s, true)", (str(uid),))
    c = connections.upsert_connection(conn, f"item-{nome}", None, "UPDATED")
    cartao = accounts.upsert_account(conn, c.id, "cc", "credit_card", None, None, None, None).id
    corrente = accounts.upsert_account(conn, c.id, "ck", "checking", None, None, None, None).id
    if nome == "b":  # fatura divergente de B: não pode aparecer no relatório de A
        _tx(
            conn,
            cartao,
            "b1",
            date(2026, 11, 4),
            "-100",
            bill_id=_fatura(conn, cartao, "fb", "900"),
        )
        return (uuid.UUID(int=0),)
    ok, falta = _fatura(conn, cartao, "ok", "1000"), _fatura(conn, cartao, "falta", "1500")
    _tx(conn, cartao, "t1", date(2026, 11, 2), "-600", NOV, bill_id=ok)
    _tx(conn, cartao, "t2", date(2026, 11, 2), "-400", competencia=JAN, bill_id=ok)  # outro mês
    _tx(conn, cartao, "t3", date(2026, 11, 3), "-1234.56", NOV, bill_id=falta)
    # paga a fatura que concilia, no mês anterior e dentro da janela do vencimento
    _tx(conn, corrente, "p1", date(2026, 10, 31), "-1000", provider_category="Credit card payment")
    _tx(conn, corrente, "d1", date(2026, 11, 5), "-50")
    # débito comum de novembro na janela: só com p1 carregado (meses vizinhos) a fatura `ok` já
    # tem pagamento e este débito conta no extrato; sem os vizinhos viraria pagamento em (b)
    _tx(conn, corrente, "d2", date(2026, 11, 8), "-1000")
    return ok, falta


@pytest.fixture(scope="module")
def ids(db_url: str, migrated: list[str]) -> Iterator[tuple[uuid.UUID, ...]]:
    with psycopg.connect(db_url) as conn:
        a = _semeia(conn, A, "a")
        _semeia(conn, B, "b")
    init_pool(db_url, local_role="finapp_app")
    try:
        yield a
    finally:
        close_pool()


def test_build_report_de_a_com_janela_competencia_e_rls(ids: tuple[uuid.UUID, ...]) -> None:
    ok, falta = ids
    with user_session(A) as conn:
        rep = build_report(conn, NOV)
    assert rep.total_spent == Decimal("2884.56")  # 600 + 1234,56 no cartão + 50 + 1000 de débito
    assert {c.bill_id: c.diff for c in rep.reconciliation} == {ok: 0, falta: Decimal("265.44")}
    assert (rep.m2.app_side, rep.m2.statement_side) == (Decimal("2884.56"), Decimal("3550"))
    assert rep.m2.diff == Decimal("-665.44")
