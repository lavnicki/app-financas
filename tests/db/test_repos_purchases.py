"""A-T3g: escolha direta, compra parcelada, chave ambígua e concorrência, com o RLS ligado."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import date

import psycopg
import pytest

from finapp.db.repos import accounts, categories, connections, purchases
from finapp.db.repos import transactions as txs

A = uuid.UUID("00000000-0000-4000-8000-0000000000a7")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b7")
C = uuid.UUID("00000000-0000-4000-8000-0000000000c7")

AsApp = Callable[[uuid.UUID | None], None]
Abrir = Callable[[], psycopg.Connection]
U = uuid.UUID | None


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
    tx = txs.TxIn.model_validate(
        {"provider_tx_id": pid, "installment_no": n, "date": date(2026, 11, 28), "amount": -10}
        | {"status": "posted", "description": None, "provider_category": None}
    )
    t = txs.upsert_transaction(conn, conta, tx).id
    txs.set_derived(conn, t, "loja", None, chave)
    return t


def _cats(conn: psycopg.Connection, *nomes: str) -> list[uuid.UUID]:
    return [categories.create_category(conn, n).id for n in nomes]


def _vigente(conn: psycopg.Connection, *ids: uuid.UUID) -> list[tuple[U, str | None]]:
    return [_linha(conn, t)[:2] for t in ids]  # type: ignore[misc]


def _linha(conn: psycopg.Connection, t: uuid.UUID) -> tuple[U, str | None, U, int | None, U, str]:
    return conn.execute(  # type: ignore[return-value]
        "select category_id, category_source, user_category_id, user_category_seq,"
        " inherited_over_category_id, inherited_over_source from transactions where id = %s",
        (t,),
    ).fetchone()


def test_correcao_vale_para_a_compra_inteira(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    p1, p2, p3 = (_parcela(conn, conta, f"p{n}", "y", n) for n in (1, 2, 3))
    mercado, saude, outros, feira, lazer = _cats(conn, "Mercado", "Saúde", "Outros", "F", "L")
    assert txs.set_category(conn, p3, outros, "map")
    assert purchases.correct_category(conn, p1, mercado)
    assert purchases.correct_category(conn, p2, saude)
    l1, l2, l3 = (_linha(conn, t) for t in (p1, p2, p3))
    assert (l1[:3], l2[:3]) == ((saude, "user", mercado), (saude, "user", saude))
    assert l3 == (saude, "installment", None, None, outros, "map")
    assert l1[3] < l2[3]  # type: ignore[operator]
    categories.merge_categories(conn, mercado, feira)  # a escolha guardada segue a junção
    categories.merge_categories(conn, outros, lazer)  # e a anterior à herança, com a origem
    assert (_linha(conn, p1)[2], _linha(conn, p3)[4:]) == (feira, (lazer, "map"))
    txs.mark_removed(conn, conta, {"p2"})  # só as ativas escolhem
    assert purchases.reconcile_purchase(conn, "y").category_id == feira
    conn.execute("update categories set archived_at = now() where id = %s", (saude,))
    with pytest.raises(LookupError, match="arquivada"):
        purchases.correct_category(conn, p3, saude)


@pytest.mark.parametrize("ultima", ["chave", "pendente"])
def test_ultima_edicao_vence_na_mesma_transacao(
    conn: psycopg.Connection, conta: uuid.UUID, ultima: str
) -> None:
    """1ª parcela (com chave) e 2ª (pendente, sem chave) corrigidas numa só transação."""
    p1, p2 = _parcela(conn, conta, "p1", "k", 1), _parcela(conn, conta, "p2", None)
    mercado, saude = _cats(conn, "Mercado", "Saúde")
    ordem = [(p1, mercado), (p2, saude)] if ultima == "pendente" else [(p2, saude), (p1, mercado)]
    for t, cat in ordem:
        assert purchases.correct_category(conn, t, cat)
    txs.set_derived(conn, p2, "loja", None, "k")  # a pendente ganha a chave
    for _ in range(2):  # repetir não muda nada
        assert purchases.reconcile_purchase(conn, "k").category_id == ordem[-1][1]
        assert _vigente(conn, p1, p2) == [(ordem[-1][1], "user")] * 2


@pytest.mark.parametrize("primeiro", ["B2", "B1"])
def test_chave_ambigua_restaura_cada_escolha(
    conn: psycopg.Connection, conta: uuid.UUID, primeiro: str
) -> None:
    """Compras A e B com a mesma chave; A1 e B2 (ainda sem chave) corrigidas, B1 chega depois."""
    a1, a3 = _parcela(conn, conta, "a1", "amb", 1), _parcela(conn, conta, "a3", "amb", 3)
    b2 = _parcela(conn, conta, "b2", None, 2)
    mercado, saude, outros = _cats(conn, "Mercado", "Saúde", "Outros")
    assert txs.set_category(conn, a3, outros, "map")
    assert purchases.correct_category(conn, a1, mercado)
    assert purchases.correct_category(conn, b2, saude)
    liberadas = []
    for chegada in ["b2", "b1"] if primeiro == "B2" else ["b1", "b2"]:
        if chegada == "b1":
            b1 = _parcela(conn, conta, "b1", "amb", 1)
            assert txs.set_category(conn, b1, outros, "rule")
        else:
            txs.set_derived(conn, b2, "loja", None, "amb")
        r = purchases.reconcile_purchase(conn, "amb")
        liberadas += r.released
        if r.category_id == saude:  # B2 antes de B1: A3 herda
            assert _vigente(conn, a3) == [(saude, "installment")]
    assert liberadas == [a3]  # A3 tinha herdado de A1 (e de B2)
    for _ in range(2):  # e na reimportação
        r = purchases.reconcile_purchase(conn, "amb")
        assert (r.category_id, r.released) == (None, [])
        esperado = [(mercado, "user"), (saude, "user"), (outros, "rule"), (outros, "map")]
        assert _vigente(conn, a1, b2, b1, a3) == esperado  # A3: a automática de antes


def test_estorno_da_parcela_que_colide(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    a1, b2 = _parcela(conn, conta, "a1", "k", 1), _parcela(conn, conta, "b2", "k", 2)
    mercado, saude = _cats(conn, "Mercado", "Saúde")
    assert purchases.correct_category(conn, a1, mercado)
    assert purchases.correct_category(conn, b2, saude)
    _parcela(conn, conta, "a2", "k", 2)
    for passo in ("estorno", "reconciliação", "reativação"):
        if passo == "estorno":
            txs.mark_removed(conn, conta, {"a2"})
        elif passo == "reativação":
            _parcela(conn, conta, "a2", "k", 2)
        assert purchases.reconcile_purchase(conn, "k").category_id is None
        assert _vigente(conn, a1, b2) == [(mercado, "user"), (saude, "user")], passo


def test_parcela_que_sai_da_compra(conn: psycopg.Connection, conta: uuid.UUID) -> None:
    a1, b2 = _parcela(conn, conta, "a1", "k", 1), _parcela(conn, conta, "b2", None, 2)
    a3 = _parcela(conn, conta, "a3", "k", 3)
    mercado, saude, outros = _cats(conn, "Mercado", "Saúde", "Outros")
    assert txs.set_category(conn, a3, outros, "map")
    assert purchases.correct_category(conn, a1, mercado)
    assert purchases.correct_category(conn, b2, saude)
    txs.set_derived(conn, b2, "loja", None, "k")
    assert purchases.reconcile_purchase(conn, "k").category_id == saude
    seqs = [_linha(conn, t)[3] for t in (a1, b2)]
    txs.set_derived(conn, a1, "loja", None, None)  # A1 efetivada sem dados de parcelamento
    assert not purchases.detach_from_purchase(conn, a1)  # `user` volta à própria escolha
    assert _vigente(conn, a1) == [(mercado, "user")]
    txs.set_derived(conn, b2, "loja", None, "k2")  # a única editada que restava muda de chave
    assert not purchases.detach_from_purchase(conn, b2)
    assert purchases.reconcile_purchase(conn, "k") == purchases.Reconciled(
        category_id=None, released=[a3]
    )
    assert _vigente(conn, a1, b2, a3) == [(mercado, "user"), (saude, "user"), (outros, "map")]
    assert [_linha(conn, t)[3] for t in (a1, b2)] == seqs  # sem avançar a ordem
    txs.set_derived(conn, b2, "loja", None, "k")  # A3 herda de novo e sai sozinha
    assert purchases.reconcile_purchase(conn, "k").category_id == saude
    categories.archive_category(conn, outros)  # a anterior arquivada: fica sem categoria
    assert purchases.detach_from_purchase(conn, a3)
    assert _linha(conn, a3)[:2] + _linha(conn, a3)[4:] == (None, None, None, None)


def test_vinculos_com_categoria_de_outro_usuario(conn: psycopg.Connection, as_app: AsApp) -> None:
    conn.execute("insert into users (id, email) values (%s, 'a@example.com')", (A,))
    conn.execute("insert into users (id, email) values (%s, 'b@example.com')", (B,))
    as_app(B)
    [dele] = _cats(conn, "Dele")
    as_app(A)
    t = _parcela(conn, _conta(conn), "p1", None)
    [minha] = _cats(conn, "Minha")
    assert purchases.correct_category(conn, t, minha)
    for gravar in (
        "update transactions set user_category_id = %s where id = %s",
        "update transactions set inherited_over_category_id = %s where id = %s",
    ):
        with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
            conn.execute(gravar, (dele, t))
    assert _linha(conn, t)[2] == minha


@pytest.fixture
def abrir(db_url: str, migrated: list[str]) -> Iterator[Abrir]:
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("insert into users (id, email) values (%s, 'c@example.com')", (C,))

    def _abrir() -> psycopg.Connection:
        c = psycopg.connect(db_url)
        c.execute("set role finapp_app")
        c.execute("select set_config('app.user_id', %s, false)", (str(C),))
        return c

    yield _abrir
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("delete from users where id = %s", (C,))


def _esperando(alvo: Callable[[], object]) -> threading.Thread:
    (t := threading.Thread(target=alvo)).start()
    t.join(0.5)
    assert t.is_alive()  # esperando a trava
    return t


def test_correcao_em_andamento_e_a_rodada(abrir: Abrir) -> None:
    with abrir() as c:
        ps = [_parcela(c, _conta(c), f"p{n}", "k", n) for n in (1, 2, 3)]
        mercado, saude = _cats(c, "Mercado", "Saúde")
        purchases.correct_category(c, ps[0], mercado)
    with abrir() as usuario:  # a rodada espera a correção e aplica a escolha confirmada
        assert purchases.correct_category(usuario, ps[0], saude)
        t = _esperando(lambda: _em(abrir, lambda c: purchases.reconcile_purchase(c, "k")))
    t.join()
    with abrir() as c:
        assert purchases.reconcile_purchase(c, "k").category_id == saude  # reimportação
        assert {v for v, _ in _vigente(c, *ps)} == {saude}


def test_rodada_vincula_antes_da_correcao(abrir: Abrir) -> None:
    with abrir() as c:  # a rodada (com a trava) vincula fevereiro; a correção espera
        conta = _conta(c)
        jan, fev = _parcela(c, conta, "jan", "k", 1), _parcela(c, conta, "fev", None)
        [saude] = _cats(c, "Saúde")
    with abrir() as rodada:
        categories.lock_categorization(rodada)
        txs.set_derived(rodada, fev, "loja", None, "k")
        purchases.reconcile_purchase(rodada, "k")
        t = _esperando(lambda: _em(abrir, lambda c: purchases.correct_category(c, fev, saude)))
    t.join()
    with abrir() as c:
        purchases.reconcile_purchase(c, "k")  # reimportação
        assert _vigente(c, jan, fev) == [(saude, "installment"), (saude, "user")]


def _em(abrir: Abrir, f: Callable[[psycopg.Connection], object]) -> None:
    with abrir() as c:
        f(c)
