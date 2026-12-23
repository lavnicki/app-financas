"""A-T3d: transações, com o RLS ligado."""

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

A = uuid.UUID("00000000-0000-4000-8000-0000000000a4")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b4")

AsApp = Callable[[uuid.UUID | None], None]


def _tx(pid: str, **muda: object) -> TxIn:
    base: dict[str, object] = {
        "provider_tx_id": pid,
        "date": date(2026, 11, 28),
        "amount": Decimal("-50.00"),
        "description": "PADARIA EXEMPLO",
        "provider_category": "Food",
        "status": "pending",
    }
    return TxIn.model_validate(base | muda)


@pytest.fixture
def conta(conn: psycopg.Connection, as_app: AsApp) -> uuid.UUID:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )
    as_app(A)
    c = connections.upsert_connection(conn, "item-a", None, "UPDATED")
    return accounts.upsert_account(conn, c.id, "acc", "credit_card", None, None, None, None).id


def _categoria(conn: psycopg.Connection, nome: str) -> uuid.UUID:
    row = conn.execute(
        "insert into categories (user_id, name)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid, %s) returning id",
        (nome,),
    ).fetchone()
    assert row is not None
    return row[0]


def test_upsert_idempotente_e_pending_para_posted(
    conn: psycopg.Connection, conta: uuid.UUID
) -> None:
    novo = txs.upsert_transaction(conn, conta, _tx("t1"))
    assert novo.outcome == "inserted"
    assert txs.upsert_transaction(conn, conta, _tx("t1")) == txs.Upserted(
        id=novo.id, outcome="unchanged"
    )
    # A competência muda (regra), o provedor manda o mesmo dado: continua igual e com o mesmo id.
    assert txs.set_derived(conn, novo.id, "padaria exemplo", date(2026, 12, 1), "k1")
    assert txs.upsert_transaction(conn, conta, _tx("t1")).outcome == "unchanged"
    postada = txs.upsert_transaction(conn, conta, _tx("t1", status="posted"))
    assert postada == txs.Upserted(id=novo.id, outcome="updated")
    lida = txs.get_transaction(conn, novo.id)
    assert lida is not None
    assert (lida.status, lida.merchant_norm, lida.competence_month) == (
        "posted",
        "padaria exemplo",
        date(2026, 12, 1),
    )
    assert conn.execute("select count(*) from transactions").fetchone() == (1,)


def test_escolha_do_usuario_sobrevive(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    t = txs.upsert_transaction(conn, conta, _tx("t1")).id
    par = txs.upsert_transaction(conn, conta, _tx("t2", amount=Decimal("50.00"))).id
    mercado, padaria = _categoria(conn, "Mercado"), _categoria(conn, "Padaria")
    assert txs.set_category(conn, t, mercado, "rule")
    assert txs.set_category(conn, t, padaria, "user")
    assert not txs.set_category(conn, t, mercado, "rule")
    assert not txs.set_category(conn, t, mercado, "installment")
    # Herdada de outra parcela: a regra não troca; outra herança e o usuário trocam.
    assert txs.set_category(conn, par, mercado, "installment")
    assert not txs.set_category(conn, par, padaria, "rule")
    assert txs.set_category(conn, par, padaria, "installment")
    assert txs.set_internal(conn, t, "transfer", "auto", par)
    assert txs.set_internal(conn, t, None, "user", None)
    assert not txs.set_internal(conn, t, "transfer", "auto", par)
    lida = txs.get_transaction(conn, t)
    assert lida is not None
    assert (lida.category_id, lida.category_source) == (padaria, "user")
    assert (lida.internal_kind, lida.internal_source, lida.internal_pair_id) == (None, "user", None)
    conn.execute("update categories set archived_at = now() where id = %s", (mercado,))
    with pytest.raises(LookupError, match="arquivada"):
        txs.set_category(conn, par, mercado, "installment")
    # O upsert do provedor não mexe nas escolhas.
    txs.upsert_transaction(conn, conta, _tx("t1", status="posted"))
    depois = txs.get_transaction(conn, t)
    assert depois is not None
    assert (depois.category_id, depois.category_source) == (padaria, "user")
    # Nem a marca de "não é transferência": a detecção automática não desfaz o que o usuário fez.
    assert not txs.set_internal(conn, t, "transfer", "auto", par)
    de_novo = txs.get_transaction(conn, t)
    assert de_novo is not None
    assert (de_novo.internal_kind, de_novo.internal_source, de_novo.internal_pair_id) == (
        None,
        "user",
        None,
    )


def test_consultas(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    nov = txs.upsert_transaction(conn, conta, _tx("t1")).id
    parcela = txs.upsert_transaction(conn, conta, _tx("t2", installment_no=2)).id
    txs.set_derived(conn, parcela, None, date(2027, 1, 1), "compra-x")
    dez = txs.upsert_transaction(conn, conta, _tx("t3", date=date(2026, 12, 2))).id
    assert [t.id for t in txs.list_month(conn, date(2026, 11, 15))] == [nov]
    assert [t.id for t in txs.list_month(conn, date(2026, 12, 1))] == [dez]
    assert [t.id for t in txs.list_month(conn, date(2027, 1, 1))] == [parcela]
    # Pela data da compra, a parcela com competência em janeiro fica no mês em que foi feita.
    assert {t.id for t in txs.list_by_date(conn, date(2026, 11, 15))} == {nov, parcela}
    assert [t.id for t in txs.list_by_date(conn, date(2026, 12, 31))] == [dez]
    virada = txs.upsert_transaction(conn, conta, _tx("t31", date=date(2027, 1, 31))).id
    txs.set_derived(conn, virada, None, date(2027, 2, 1), None)
    assert [t.id for t in txs.list_by_date(conn, date(2027, 1, 1))] == [virada]
    assert txs.list_by_date(conn, date(2027, 2, 1)) == []
    assert [t.id for t in txs.list_by_purchase_key(conn, "compra-x")] == [parcela]
    outro = txs.upsert_transaction(conn, conta, _tx("t4", date=date(2026, 12, 3))).id
    txs.set_derived(conn, outro, "mercado exemplo", None, None)  # outro estabelecimento
    for t in (nov, dez):
        txs.set_derived(conn, t, "padaria exemplo", None, None)
    txs.set_derived(conn, parcela, "padaria exemplo", date(2027, 1, 1), "compra-x")
    assert [
        t.id for t in txs.list_by_merchant_from(conn, "padaria exemplo", date(2026, 12, 9))
    ] == [
        dez,
        parcela,
    ]
    achada = txs.get_by_provider_id(conn, conta, "t3")
    assert achada is not None
    assert achada.id == dez


def test_por_fatura_em_qualquer_data(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    fatura, outra = (accounts.ensure_bill(conn, conta, b) for b in ("b-1", "b-2"))
    antiga = _tx("t1", date=date(2020, 1, 5), bill_id=fatura)
    ids = [txs.upsert_transaction(conn, conta, t).id for t in (antiga, _tx("t2", bill_id=outra))]
    cx = conn.execute("select connection_id from accounts where id = %s", (conta,)).fetchone()
    assert cx is not None
    vizinha = accounts.upsert_account(conn, cx[0], "acc-2", "checking", None, None, None, None)
    txs.upsert_transaction(conn, vizinha.id, _tx("t3", bill_id=fatura))  # outra conta: fica fora
    assert [t.id for t in txs.list_by_bill(conn, conta, fatura)] == ids[:1]


def test_estorno(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    for pid in ("t1", "t2", "t3"):
        txs.upsert_transaction(conn, conta, _tx(pid))
    txs.upsert_transaction(conn, conta, _tx("velha", date=date(2026, 1, 1)))
    assert txs.active_provider_ids(conn, conta, date(2026, 11, 1)) == {"t1", "t2", "t3"}
    assert txs.mark_removed(conn, conta, {"t2"}) == 1
    assert txs.mark_removed(conn, conta, {"t2"}) == 0
    assert txs.active_provider_ids(conn, conta, date(2026, 11, 1)) == {"t1", "t3"}
    # Voltou no provedor: o upsert limpa o estorno.
    assert txs.upsert_transaction(conn, conta, _tx("t2")).outcome == "updated"
    assert txs.active_provider_ids(conn, conta, date(2026, 11, 1)) == {"t1", "t2", "t3"}


def test_outro_usuario(conn: psycopg.Connection, as_app: AsApp, conta: uuid.UUID) -> None:
    t = txs.upsert_transaction(conn, conta, _tx("t1")).id
    as_app(B)
    assert txs.get_transaction(conn, t) is None
    assert txs.list_month(conn, date(2026, 11, 1)) == []
    assert txs.list_by_date(conn, date(2026, 11, 1)) == []
    assert txs.active_provider_ids(conn, conta, date(2026, 1, 1)) == set()
    assert txs.mark_removed(conn, conta, {"t1"}) == 0
    assert not txs.set_category(conn, t, None, "user")
    assert not txs.set_derived(conn, t, "x", None, None)
    assert not txs.set_internal(conn, t, None, "user", None)
    as_app(A)
    lida = txs.get_transaction(conn, t)
    assert lida is not None
    assert (lida.removed_at, lida.merchant_norm, lida.internal_source) == (None, None, None)
