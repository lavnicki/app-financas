"""A-T3g2: concorrência da compra parcelada (correção e rodada), com duas conexões reais."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import date

import psycopg
import pytest

from finapp.db.repos import accounts, categories, connections, purchases
from finapp.db.repos import transactions as txs

C = uuid.UUID("00000000-0000-4000-8000-0000000000c8")

Abrir = Callable[[], psycopg.Connection]
Fim = Callable[[], None]
Esperando = Callable[
    [psycopg.Connection, psycopg.Connection, Callable[[psycopg.Connection], object]], Fim
]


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


def _vigente(conn: psycopg.Connection, *ids: uuid.UUID) -> list[tuple[object, ...]]:
    sql_ = "select category_id, category_source from transactions where id = %s"
    return [tuple(conn.execute(sql_, (t,)).fetchone() or ()) for t in ids]


@pytest.fixture
def abrir(db_url: str, migrated: list[str]) -> Iterator[Abrir]:
    """Conexões próprias do usuário C, fora da transação do teste (apagado no fim)."""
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


@pytest.fixture
def esperando(db_url: str) -> Esperando:
    """Como em `test_repos_categories_merge.py`: `alvo(c)` numa thread, bloqueio de `c` pela
    `primeira` comprovado por `pg_blocking_pids` (prazo de 10 s); `fim()` confirma a
    `primeira` antes de esperar a thread e repassa a exceção dela."""

    def _esperando(
        primeira: psycopg.Connection,
        c: psycopg.Connection,
        alvo: Callable[[psycopg.Connection], object],
    ) -> Fim:
        erros: list[BaseException] = []
        c.execute("set local lock_timeout = '15s'")

        def rodar() -> None:
            try:
                alvo(c)
            except BaseException as e:  # repassada em `fim`
                erros.append(e)

        t = threading.Thread(target=rodar)
        t.start()
        try:
            with psycopg.connect(db_url, autocommit=True) as monitor:
                prazo = time.monotonic() + 10
                consulta = "select %s = any(pg_blocking_pids(%s))"
                pids = (primeira.info.backend_pid, c.info.backend_pid)
                while not (r := monitor.execute(consulta, pids).fetchone()) or not r[0]:
                    assert t.is_alive(), "terminou sem ficar bloqueada"
                    assert time.monotonic() < prazo, "não ficou bloqueada no prazo"
                    time.sleep(0.02)
        except BaseException as falha:
            primeira.rollback()
            t.join(20)
            if erros:
                raise erros[0] from falha
            raise

        def fim() -> None:
            try:
                primeira.commit()
            finally:
                t.join(20)
            assert not t.is_alive()
            if erros:
                raise erros[0]
            c.commit()

        return fim

    return _esperando


def test_correcao_em_andamento_e_a_rodada(abrir: Abrir, esperando: Esperando) -> None:
    """A rodada espera a correção e aplica a escolha confirmada em todas as parcelas."""
    with abrir() as c:
        ps = [_parcela(c, _conta(c), f"p{n}", "k", n) for n in (1, 2, 3)]
        mercado, saude = (categories.create_category(c, n).id for n in ("Mercado", "Saúde"))
        purchases.correct_category(c, ps[0], mercado)
    with abrir() as usuario, abrir() as rodada:
        assert purchases.correct_category(usuario, ps[0], saude)
        fim = esperando(usuario, rodada, lambda x: purchases.reconcile_purchase(x, "k"))
        fim()
    esperado = [(saude, "user"), (saude, "installment"), (saude, "installment")]
    with abrir() as c:
        assert _vigente(c, *ps) == esperado  # logo depois dos dois commits
        assert purchases.reconcile_purchase(c, "k").category_id == saude  # reimportação
        assert _vigente(c, *ps) == esperado


def test_rodada_vincula_antes_da_correcao(abrir: Abrir, esperando: Esperando) -> None:
    """A rodada (com a trava) vincula fevereiro a janeiro; a correção espera e lê a chave."""
    with abrir() as c:
        conta = _conta(c)
        jan, fev = _parcela(c, conta, "jan", "k", 1), _parcela(c, conta, "fev", None)
        saude = categories.create_category(c, "Saúde").id
    with abrir() as rodada, abrir() as usuario:
        categories.lock_categorization(rodada)
        txs.set_derived(rodada, fev, "loja", None, "k")
        purchases.reconcile_purchase(rodada, "k")
        fim = esperando(rodada, usuario, lambda x: purchases.correct_category(x, fev, saude))
        fim()
    esperado = [(saude, "installment"), (saude, "user")]
    with abrir() as c:
        assert _vigente(c, jan, fev) == esperado  # antes de reconciliar de novo
        purchases.reconcile_purchase(c, "k")  # reimportação
        assert _vigente(c, jan, fev) == esperado
