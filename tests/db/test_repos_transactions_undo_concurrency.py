"""#157: desfazer lados opostos de um par ao mesmo tempo não dá deadlock (duas conexões reais)."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest

from finapp.db.repos import accounts, connections
from finapp.db.repos import transactions as txs

D = uuid.UUID("00000000-0000-4000-8000-0000000000d7")


@pytest.fixture
def abrir(db_url: str, migrated: list[str]) -> Iterator[Callable[[], psycopg.Connection[Any]]]:
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("insert into users (id, email) values (%s, 'd@example.com')", (D,))

    def _abrir() -> psycopg.Connection[Any]:
        c = psycopg.connect(db_url)
        c.execute("set role finapp_app")
        c.execute("select set_config('app.user_id', %s, false)", (str(D),))
        return c

    yield _abrir
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("delete from users where id = %s", (D,))


def test_lados_opostos_serializam_pela_trava_do_usuario(
    db_url: str, abrir: Callable[[], psycopg.Connection[Any]]
) -> None:
    c1, c2 = abrir(), abrir()
    try:
        item = connections.upsert_connection(c1, "item-d", None, "UPDATED")
        conta = accounts.upsert_account(c1, item.id, "acc", "checking", None, None, None, None).id
        ids = []
        for n, valor in enumerate((-300, 300)):
            tx = txs.TxIn.model_validate(
                {"provider_tx_id": f"p{n}", "installment_no": None, "date": "2026-12-03"}
                | {"amount": valor, "status": "posted", "description": None}
                | {"provider_category": None}
            )
            ids.append(txs.upsert_transaction(c1, conta, tx).id)
        saida, entrada = ids
        txs.set_internal(c1, saida, "transfer", "auto", entrada)
        txs.set_internal(c1, entrada, "transfer", "auto", saida)
        c1.commit()

        assert txs.undo_internal(c1, saida)  # c1 segura a trava (sem commit)
        erros: list[BaseException] = []

        def rodar() -> None:
            try:
                txs.undo_internal(c2, entrada)
            except BaseException as e:
                erros.append(e)

        c2.execute("set local lock_timeout = '15s'")
        t = threading.Thread(target=rodar)
        t.start()
        with psycopg.connect(db_url, autocommit=True) as mon:
            prazo = time.monotonic() + 10
            q = "select l.locktype from pg_locks l where l.pid = %s and not l.granted"
            while not (r := mon.execute(q, (c2.info.backend_pid,)).fetchone()):
                assert time.monotonic() < prazo, "c2 não esperou"
                time.sleep(0.02)
        # espera na trava do usuário, antes de tocar em qualquer linha do par
        assert r[0] == "advisory"
        c1.commit()
        t.join(20)
        assert not t.is_alive()
        assert not erros
        c2.commit()
        linhas = c1.execute(
            "select internal_kind, internal_source, internal_pair_id from transactions"
            " where id in (%s, %s)",
            (saida, entrada),
        ).fetchall()
        assert linhas == [(None, "user", None)] * 2
    finally:
        c1.close()
        c2.close()
