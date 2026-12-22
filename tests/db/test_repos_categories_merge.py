"""A-T3e2: trava de categorização e junção de categorias, com o RLS ligado e concorrência."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from finapp.db.repos import accounts, categories, connections
from finapp.db.repos import transactions as txs

A = uuid.UUID("00000000-0000-4000-8000-0000000000a5")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b5")
C = uuid.UUID("00000000-0000-4000-8000-0000000000c5")
D = uuid.UUID("00000000-0000-4000-8000-0000000000d5")

AsApp = Callable[[uuid.UUID | None], None]
Abrir = Callable[[uuid.UUID], psycopg.Connection]
Fim = Callable[[], None]
Esperando = Callable[
    [psycopg.Connection, psycopg.Connection, Callable[[psycopg.Connection], object]], Fim
]


@pytest.fixture(autouse=True)
def dois_usuarios(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )
    conn.execute("insert into provider_category_map values ('Food', 'Alimentação', null)")


def _tx(conn: psycopg.Connection, conta: uuid.UUID, pid: str, dia: date) -> uuid.UUID:
    tx = txs.TxIn(
        provider_tx_id=pid,
        date=dia,
        amount=Decimal("-1"),
        description=None,
        provider_category=None,
        status="posted",
    )
    return txs.upsert_transaction(conn, conta, tx).id


def test_juntar_categorias(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(B)  # B tem uma categoria com o mesmo nome: não pode ser tocada
    de_b = categories.create_category(conn, "Feira")
    categories.upsert_provider_map(conn, "Groceries", de_b.id)
    as_app(A)
    categories.ensure_defaults(conn, {"mercado": "Mercado", "outros": "Outros"})
    padrao = categories.default_ids(conn)
    feira = categories.create_category(conn, "Feira").id
    cx = connections.upsert_connection(conn, "item", None, "UPDATED")
    conta = accounts.upsert_account(conn, cx.id, "acc", "checking", None, None, None, None).id
    meses = [_tx(conn, conta, "t1", date(2026, 10, 5)), _tx(conn, conta, "t2", date(2026, 11, 5))]
    for t in meses:
        txs.set_category(conn, t, feira, "user")
    conn.execute(
        "insert into category_rules (user_id, merchant_norm, category_id)"
        " values (%s, 'feira do bairro', %s)",
        (A, feira),
    )
    categories.upsert_provider_map(conn, "Groceries", feira)

    categories.merge_categories(conn, padrao["mercado"], feira)  # antes de qualquer sync
    assert categories.default_ids(conn) == {"mercado": feira, "outros": padrao["outros"]}
    categories.merge_categories(conn, feira, padrao["outros"])  # junção em cadeia

    alvo = padrao["outros"]
    assert {txs.get_transaction(conn, t).category_id for t in meses} == {alvo}  # type: ignore[union-attr]
    assert conn.execute("select category_id from category_rules").fetchall() == [(alvo,)]
    assert categories.user_provider_map(conn) == {"Groceries": alvo}
    assert categories.default_ids(conn) == {"mercado": alvo, "outros": alvo}
    assert [c.name for c in categories.list_categories(conn)] == ["Outros"]
    # De outro usuário; para uma arquivada; autojunção (criaria ciclo no fallback).
    for origem, destino in ((de_b.id, alvo), (alvo, feira), (alvo, alvo)):
        with pytest.raises(LookupError):
            categories.merge_categories(conn, origem, destino)
    assert categories.default_ids(conn) == {"mercado": alvo, "outros": alvo}
    as_app(B)
    assert [c.id for c in categories.list_categories(conn)] == [de_b.id]
    assert categories.user_provider_map(conn) == {"Groceries": de_b.id}
    as_app(None)
    assert conn.execute(
        "select category_name from provider_category_map where user_id is null"
    ).fetchall() == [("Alimentação",)]


@pytest.fixture
def abrir(db_url: str, migrated: list[str]) -> Iterator[Callable[[uuid.UUID], psycopg.Connection]]:
    """Conexões próprias, fora da transação do teste, para os usuários C e D (apagados no fim)."""
    novos = "insert into users (id, email) values (%s, 'c@example.com'), (%s, 'd@example.com')"
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute(novos, (C, D))

    def _abrir(uid: uuid.UUID) -> psycopg.Connection:
        c = psycopg.connect(db_url)
        c.execute("set role finapp_app")
        c.execute("select set_config('app.user_id', %s, false)", (str(uid),))
        return c

    yield _abrir
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("delete from users where id = any(%s)", ([C, D],))


@pytest.fixture
def esperando(db_url: str) -> Esperando:
    """`esperando(primeira, c, alvo)`: roda `alvo(c)` numa thread e comprova, por
    `pg_blocking_pids` (prazo de 10 s), que `c` ficou bloqueada. Devolve `fim()`, que confirma
    `primeira` antes de esperar a thread e repassa a exceção dela. Se a espera não se
    comprova, `primeira` é desfeita antes de esperar a thread: o teste não pendura."""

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
                # Bloqueada pela `primeira`, não por uma sessão qualquer.
                consulta = "select %s = any(pg_blocking_pids(%s))"
                pids = (primeira.info.backend_pid, c.info.backend_pid)
                while not (r := monitor.execute(consulta, pids).fetchone()) or not r[0]:
                    assert t.is_alive(), "terminou sem ficar bloqueada"
                    assert time.monotonic() < prazo, "não ficou bloqueada no prazo"
                    time.sleep(0.02)
        except BaseException as falha:
            primeira.rollback()
            t.join(20)
            if erros:  # a causa real é a da thread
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

        return fim

    return _esperando


def test_juncoes_inversas_concorrentes(abrir: Abrir, esperando: Esperando) -> None:
    """Outros → Mercado e Mercado → Outros ao mesmo tempo: só uma vence, sem ciclo."""
    with abrir(C) as c:
        categories.ensure_defaults(c, {"mercado": "Mercado", "outros": "Outros"})
        m, o = (categories.default_ids(c)[k] for k in ("mercado", "outros"))
    with abrir(C) as primeira, abrir(C) as inversa:  # a inversa espera o commit e revalida
        categories.merge_categories(primeira, o, m)
        fim = esperando(primeira, inversa, lambda x: categories.merge_categories(x, m, o))
        with pytest.raises(LookupError):
            fim()
    with abrir(C) as c:
        assert categories.default_ids(c) == {"mercado": m, "outros": m}
        assert [x.id for x in categories.list_categories(c)] == [m]


def test_juncao_e_gravacao_concorrentes(abrir: Abrir, esperando: Esperando) -> None:
    """A rodada leu o id de Mercado; a junção em Restaurante espera a gravação ou a recusa."""
    with abrir(C) as c:
        cx = connections.upsert_connection(c, "item-j", None, "UPDATED")
        conta = accounts.upsert_account(c, cx.id, "a", "checking", None, None, None, None).id
        t1, t2 = (_tx(c, conta, p, date(2026, 11, 2)) for p in ("j1", "j2"))
        m1, r1, m2, r2 = (categories.create_category(c, n).id for n in ("M1", "R1", "M2", "R2"))
    with abrir(C) as rodada, abrir(C) as juncao:  # grava antes: a junção espera e move a compra
        assert txs.set_category(rodada, t1, m1, "map")
        fim = esperando(rodada, juncao, lambda x: categories.merge_categories(x, m1, r1))
        fim()
    with abrir(C) as rodada:  # junção antes: a gravação com o id lido é recusada
        categories.merge_categories(rodada, m2, r2)
        rodada.commit()
        with pytest.raises(LookupError):
            txs.set_category(rodada, t2, m2, "map")
    with abrir(C) as c:
        lidas = [txs.get_transaction(c, t) for t in (t1, t2)]
        assert [x.category_id for x in lidas if x] == [r1, None]


def test_trava_de_categorizacao(abrir: Abrir, esperando: Esperando) -> None:
    """A 2ª conexão do mesmo usuário espera o commit da 1ª; a trava de C não bloqueia D."""
    with abrir(C) as primeira, abrir(C) as segunda, abrir(D) as outro:
        categories.lock_categorization(primeira)
        outro.execute("set local lock_timeout = '2s'")
        categories.lock_categorization(outro)  # bloqueada, daria LockNotAvailable
        fim = esperando(primeira, segunda, categories.lock_categorization)
        fim()


def test_juncao_toma_a_trava_de_categorizacao(abrir: Abrir, esperando: Esperando) -> None:
    """Só a trava de categorização segura a junção (nenhuma linha de categoria está travada)."""
    with abrir(C) as c:
        a, b = (categories.create_category(c, n).id for n in ("Origem", "Destino"))
        c.commit()
    with abrir(C) as primeira, abrir(C) as segunda:
        categories.lock_categorization(primeira)
        fim = esperando(primeira, segunda, lambda x: categories.merge_categories(x, a, b))
        fim()
    with abrir(C) as c:
        assert [x.id for x in categories.list_categories(c)] == [b]


def test_padroes_concorrentes(abrir: Abrir, esperando: Esperando) -> None:
    """A 2ª `ensure_defaults` espera a 1ª (que cria e arquiva Mercado), relê e devolve False."""
    padrao = {"mercado": "Mercado", "outros": "Outros"}
    with abrir(C) as primeira, abrir(C) as segunda:
        assert categories.ensure_defaults(primeira, padrao)
        assert categories.archive_category(primeira, categories.default_ids(primeira)["mercado"])
        feito: list[bool] = []
        fim = esperando(
            primeira, segunda, lambda x: feito.append(categories.ensure_defaults(x, padrao))
        )
        fim()
        assert feito == [False]
        assert [c.name for c in categories.list_categories(segunda)] == ["Outros"]


def test_adocao_e_arquivamento_concorrentes(abrir: Abrir, esperando: Esperando) -> None:
    """A adota `Outros` (já juntada em Destino); B tenta arquivar Destino: espera e é recusada."""
    with abrir(C) as c:
        outros, destino = (categories.create_category(c, n).id for n in ("Outros", "Destino"))
        juntar = "update categories set merged_into = %s, archived_at = now() where id = %s"
        c.execute(juntar, (destino, outros))
    with abrir(C) as primeira, abrir(C) as segunda:
        assert categories.ensure_defaults(primeira, {"outros": "Outros"})
        fim = esperando(primeira, segunda, lambda x: categories.archive_category(x, destino))
        with pytest.raises(ValueError, match="fallback"):
            fim()
    with abrir(C) as c:
        assert categories.default_ids(c) == {"outros": destino}
        assert [x.id for x in categories.list_categories(c)] == [destino]


def test_esperando_repassa_a_excecao_da_thread(abrir: Abrir, esperando: Esperando) -> None:
    """Se `alvo` falha antes de bloquear, a causa da thread chega ao teste."""

    def falha(_: psycopg.Connection) -> None:
        raise RuntimeError("causa da thread")

    with abrir(C) as primeira, abrir(C) as segunda, pytest.raises(RuntimeError, match="causa"):
        esperando(primeira, segunda, falha)
