"""A-T3e: migração 0004 e categorias (padrão, mapa do usuário, junção), com o RLS ligado."""

from __future__ import annotations

import threading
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


def test_categorias_padrao_uma_vez(conn: psycopg.Connection, as_app: AsApp) -> None:
    padrao = {"mercado": "Mercado", "outros": "Outros"}
    as_app(A)
    assert categories.ensure_defaults(conn, padrao)
    ids = categories.default_ids(conn)
    assert categories.rename_category(conn, ids["mercado"], "Supermercado")
    assert not categories.ensure_defaults(conn, padrao)
    assert [c.name for c in categories.list_categories(conn)] == ["Outros", "Supermercado"]
    assert categories.default_ids(conn) == ids  # a renomeada é achada pela chave
    assert categories.archive_category(conn, ids["mercado"])  # sem junção: vai para o fallback
    assert categories.default_ids(conn) == {"mercado": ids["outros"], "outros": ids["outros"]}
    with pytest.raises(ValueError, match="fallback"):
        categories.archive_category(conn, ids["outros"])
    as_app(B)  # cada usuário tem as suas
    assert categories.ensure_defaults(conn, padrao)
    assert set(categories.default_ids(conn).values()).isdisjoint(ids.values())


def test_crud(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c = categories.create_category(conn, "Pets")
    assert categories.rename_category(conn, c.id, "Animais")
    assert categories.archive_category(conn, c.id)
    assert categories.list_categories(conn) == []
    [arquivada] = categories.list_categories(conn, include_archived=True)
    assert (arquivada.name, arquivada.archived_at is not None) == ("Animais", True)
    as_app(B)
    assert not categories.rename_category(conn, c.id, "x")
    assert not categories.archive_category(conn, c.id)
    as_app(A)
    with pytest.raises(psycopg.errors.UniqueViolation):  # nome único sem caixa (aborta a transação)
        categories.create_category(conn, "ANIMAIS")


def test_mapa_do_usuario_pelo_id(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    mercado = categories.create_category(conn, "Mercado")
    categories.upsert_provider_map(conn, "Food", mercado.id)
    # Renomear e criar outra com o nome antigo não muda o vínculo.
    assert categories.rename_category(conn, mercado.id, "Feira")
    categories.create_category(conn, "Mercado")
    assert categories.user_provider_map(conn) == {"Food": mercado.id}
    assert categories.archive_category(conn, mercado.id)  # arquivada: sai do mapa ativo
    assert categories.user_provider_map(conn) == {}
    as_app(B)
    assert categories.user_provider_map(conn) == {}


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


def _esperando(alvo: Callable[[], object]) -> threading.Thread:
    """Inicia `alvo` numa thread e confere que ela ficou esperando uma trava."""
    t = threading.Thread(target=alvo)
    t.start()
    t.join(0.5)
    assert t.is_alive()
    return t


def _juntar(abrir: Abrir, origem: uuid.UUID, destino: uuid.UUID, erros: list[Exception]) -> None:
    with abrir(C) as c:
        try:
            categories.merge_categories(c, origem, destino)
        except LookupError as e:
            erros.append(e)


def test_juncoes_inversas_concorrentes(abrir: Abrir) -> None:
    """Outros → Mercado e Mercado → Outros ao mesmo tempo: só uma vence, sem ciclo."""
    with abrir(C) as c:
        categories.ensure_defaults(c, {"mercado": "Mercado", "outros": "Outros"})
        m, o = (categories.default_ids(c)[k] for k in ("mercado", "outros"))
    erros: list[Exception] = []
    with abrir(C) as primeira:  # a inversa espera o commit e revalida
        categories.merge_categories(primeira, o, m)
        inversa = _esperando(lambda: _juntar(abrir, m, o, erros))
    inversa.join()
    assert len(erros) == 1
    with abrir(C) as c:
        assert categories.default_ids(c) == {"mercado": m, "outros": m}
        assert [x.id for x in categories.list_categories(c)] == [m]


def test_juncao_e_gravacao_concorrentes(abrir: Abrir) -> None:
    """A rodada leu o id de Mercado; a junção em Restaurante espera a gravação ou a recusa."""
    with abrir(C) as c:
        cx = connections.upsert_connection(c, "item-j", None, "UPDATED")
        conta = accounts.upsert_account(c, cx.id, "a", "checking", None, None, None, None).id
        t1, t2 = (_tx(c, conta, p, date(2026, 11, 2)) for p in ("j1", "j2"))
        m1, r1, m2, r2 = (categories.create_category(c, n).id for n in ("M1", "R1", "M2", "R2"))
    with abrir(C) as rodada:  # grava antes: a junção espera e depois move a compra
        assert txs.set_category(rodada, t1, m1, "map")
        juncao = _esperando(lambda: _juntar(abrir, m1, r1, []))
    juncao.join()
    with abrir(C) as rodada:  # junção antes: a gravação com o id lido é recusada
        categories.merge_categories(rodada, m2, r2)
        rodada.commit()
        with pytest.raises(LookupError):
            txs.set_category(rodada, t2, m2, "map")
    with abrir(C) as c:
        lidas = [txs.get_transaction(c, t) for t in (t1, t2)]
        assert [x.category_id for x in lidas if x] == [r1, None]


def test_trava_de_categorizacao(abrir: Abrir) -> None:
    """A 2ª conexão do mesmo usuário espera o commit da 1ª; a trava de C não bloqueia D."""
    with abrir(C) as primeira, abrir(C) as segunda, abrir(D) as outro:
        categories.lock_categorization(primeira)
        outro.execute("set lock_timeout = '2s'")
        categories.lock_categorization(outro)  # bloqueada, daria LockNotAvailable
        espera = _esperando(lambda: categories.lock_categorization(segunda))
        primeira.commit()
        espera.join(5)
        assert not espera.is_alive()


def test_vinculo_com_categoria_de_outro_usuario(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(B)
    dele = categories.create_category(conn, "Dele").id
    as_app(A)
    minha = categories.create_category(conn, "Minha").id
    categories.upsert_provider_map(conn, "Food", minha)
    for tentar in (
        lambda: categories.upsert_provider_map(conn, "Food", dele),
        lambda: conn.execute("update categories set merged_into = %s where id = %s", (dele, minha)),
    ):
        with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
            tentar()
    assert categories.user_provider_map(conn) == {"Food": minha}
    assert [c.merged_into for c in categories.list_categories(conn)] == [None]
