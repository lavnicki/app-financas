"""A-T3g: escolha direta, compra parcelada, chave ambígua e concorrência, com o RLS ligado."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from finapp.db.repos import accounts, categories, connections, purchases
from finapp.db.repos import transactions as txs

A = uuid.UUID("00000000-0000-4000-8000-0000000000a7")

AsApp = Callable[[uuid.UUID | None], None]
Estado = tuple[uuid.UUID | None, str | None, uuid.UUID | None, int | None]


@pytest.fixture
def conta(conn: psycopg.Connection, as_app: AsApp) -> uuid.UUID:
    conn.execute("insert into users (id, email) values (%s, 'a@example.com')", (A,))
    as_app(A)
    return _conta(conn)


def _conta(conn: psycopg.Connection) -> uuid.UUID:
    c = connections.upsert_connection(conn, "item-p", None, "UPDATED")
    return accounts.upsert_account(conn, c.id, "acc", "credit_card", None, None, None, None).id


def _parcela(
    conn: psycopg.Connection, conta: uuid.UUID, pid: str, chave: str | None, n: int | None = None
) -> uuid.UUID:
    tx = txs.TxIn(
        installment_no=n,
        provider_tx_id=pid,
        date=date(2026, 11, 28),
        amount=Decimal("-10"),
        description=None,
        provider_category=None,
        status="posted",
    )
    t = txs.upsert_transaction(conn, conta, tx).id
    txs.set_derived(conn, t, "loja", None, chave)
    return t


def _categoria(conn: psycopg.Connection, nome: str) -> uuid.UUID:
    return categories.create_category(conn, nome).id


def _estado(conn: psycopg.Connection, ids: list[uuid.UUID]) -> list[Estado]:
    return [
        conn.execute(
            "select category_id, category_source, user_category_id, user_category_seq"
            " from transactions where id = %s",
            (t,),
        ).fetchone()  # type: ignore[misc]
        for t in ids
    ]


def test_correcao_vale_para_a_compra_inteira(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    p1, p2, p3 = (_parcela(conn, conta, f"p{n}", "y", n) for n in (1, 2, 3))
    mercado, saude, feira = (_categoria(conn, n) for n in ("Mercado", "Saúde", "Feira"))
    assert purchases.reconcile_purchase(conn, "y") is None  # sem escolha do usuário
    assert purchases.correct_category(conn, p1, mercado)
    assert purchases.correct_category(conn, p2, saude)
    e1, e2, e3 = _estado(conn, [p1, p2, p3])
    assert [e[:2] for e in (e1, e2, e3)] == [
        (saude, "user"),
        (saude, "user"),
        (saude, "installment"),
    ]
    assert (e1[2], e2[2], e3[2]) == (mercado, saude, None)  # cada escolha fica guardada
    assert e1[3] < e2[3]  # type: ignore[operator]
    assert e3[3] is None  # a propagação não ganha ordem
    categories.merge_categories(conn, mercado, feira)  # a escolha guardada segue a junção
    assert _estado(conn, [p1])[0][2] == feira
    conn.execute("update categories set archived_at = now() where id = %s", (saude,))
    with pytest.raises(LookupError, match="arquivada"):
        purchases.correct_category(conn, p3, saude)


@pytest.mark.parametrize("ultima", ["chave", "pendente"])
def test_ultima_edicao_vence_na_mesma_transacao(
    conn: psycopg.Connection, conta: uuid.UUID, ultima: str
) -> None:
    """1ª parcela (com chave) e 2ª (pendente, sem chave) corrigidas numa só transação."""
    p1, p2 = _parcela(conn, conta, "p1", "k", 1), _parcela(conn, conta, "p2", None)
    mercado, saude = _categoria(conn, "Mercado"), _categoria(conn, "Saúde")
    ordem = [(p1, mercado), (p2, saude)]
    if ultima == "chave":
        ordem.reverse()
    for t, cat in ordem:
        assert purchases.correct_category(conn, t, cat)
    txs.set_derived(conn, p2, "loja", None, "k")  # a pendente ganha a chave
    esperada = ordem[-1][1]
    assert purchases.reconcile_purchase(conn, "k") == esperada
    antes = _estado(conn, [p1, p2])
    assert [e[:2] for e in antes] == [(esperada, "user"), (esperada, "user")]
    assert purchases.reconcile_purchase(conn, "k") == esperada  # reimportar não muda nada
    assert _estado(conn, [p1, p2]) == antes


@pytest.mark.parametrize("primeiro", ["B2", "B1"])
def test_chave_ambigua_restaura_cada_escolha(
    conn: psycopg.Connection, conta: uuid.UUID, primeiro: str
) -> None:
    """Compras A e B com a mesma chave; A1 e B2 (ainda sem chave) corrigidas, B1 chega depois."""
    a1, a3 = _parcela(conn, conta, "a1", "amb", 1), _parcela(conn, conta, "a3", "amb", 3)
    b2 = _parcela(conn, conta, "b2", None, 2)
    mercado, saude, outros = (_categoria(conn, n) for n in ("Mercado", "Saúde", "Outros"))
    assert purchases.correct_category(conn, a1, mercado)
    assert purchases.correct_category(conn, b2, saude)
    for chegada in [b2, None] if primeiro == "B2" else [None, b2]:
        if chegada is None:
            b1 = _parcela(conn, conta, "b1", "amb", 1)
            assert txs.set_category(conn, b1, outros, "map")
        else:
            txs.set_derived(conn, b2, "loja", None, "amb")
        if purchases.reconcile_purchase(conn, "amb") == saude:  # B2 antes de B1: A3 herda
            assert _estado(conn, [a3])[0][:2] == (saude, "installment")
    for _ in range(2):  # e na reimportação
        assert purchases.reconcile_purchase(conn, "amb") is None
        assert [e[:2] for e in _estado(conn, [a1, b2, b1, a3])] == [
            (mercado, "user"),
            (saude, "user"),
            (outros, "map"),
            (None, None),  # a herdada volta a ser decidida pela rodada
        ]


def test_correcao_durante_a_importacao_prevalece(db_url: str, migrated: list[str]) -> None:
    """A rodada espera a correção em andamento e aplica a escolha confirmada."""
    with psycopg.connect(db_url, autocommit=True) as su:
        u = su.execute("insert into users (email) values ('c@example.com') returning id").fetchone()
        assert u is not None
    uid, resultado = u[0], []

    def abrir() -> psycopg.Connection:
        c = psycopg.connect(db_url)
        c.execute("set role finapp_app")
        c.execute("select set_config('app.user_id', %s, false)", (str(uid),))
        return c

    try:
        with abrir() as c:
            conta = _conta(c)
            ps = [_parcela(c, conta, f"p{n}", "k", n) for n in (1, 2, 3)]
            mercado, saude = _categoria(c, "Mercado"), _categoria(c, "Saúde")
            purchases.correct_category(c, ps[0], mercado)
        with abrir() as usuario:
            assert purchases.correct_category(usuario, ps[0], saude)  # trava a compra

            def rodada() -> None:
                with abrir() as c:
                    resultado.append(purchases.reconcile_purchase(c, "k"))

            t = threading.Thread(target=rodada)
            t.start()
            t.join(0.5)
            assert t.is_alive()  # a rodada espera a correção
        t.join()
        assert resultado == [saude]
        with abrir() as c:
            assert {e[0] for e in _estado(c, ps)} == {saude}
            assert purchases.reconcile_purchase(c, "k") == saude  # reimportação
    finally:
        with psycopg.connect(db_url, autocommit=True) as su:
            su.execute("delete from users where id = %s", (uid,))


def test_parcela_que_sai_da_compra_devolve_a_escolha(
    conn: psycopg.Connection, conta: uuid.UUID
) -> None:
    """B2 entra na chave de A1 e depois muda de chave (o valor efetivado mudou a A-T10)."""
    a1, b2 = _parcela(conn, conta, "a1", "k", 1), _parcela(conn, conta, "b2", None, 2)
    mercado, saude = _categoria(conn, "Mercado"), _categoria(conn, "Saúde")
    assert purchases.correct_category(conn, a1, mercado)
    assert purchases.correct_category(conn, b2, saude)
    txs.set_derived(conn, b2, "loja", None, "k")
    assert purchases.reconcile_purchase(conn, "k") == saude
    seqs = [e[3] for e in _estado(conn, [a1, b2])]
    txs.set_derived(conn, b2, "loja", None, "k2")
    for chave, cat in (("k", mercado), ("k2", saude)):  # a anterior e a nova
        assert purchases.reconcile_purchase(conn, chave) == cat
    estado = _estado(conn, [a1, b2])
    assert [e[:2] for e in estado] == [(mercado, "user"), (saude, "user")]
    assert [e[3] for e in estado] == seqs  # sem avançar a ordem
