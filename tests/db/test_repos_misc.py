"""A-T3e: categorias, mapa, regras, alertas e rodadas, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from finapp.db.repos import accounts, alerts, categories, connections, rules, sync_runs
from finapp.db.repos import transactions as txs

A = uuid.UUID("00000000-0000-4000-8000-0000000000a5")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b5")

AsApp = Callable[[uuid.UUID | None], None]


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
    cx = connections.upsert_connection(conn, "item", None, "UPDATED", None)
    conta = accounts.upsert_account(conn, cx.id, "acc", "checking", None, None, None, None).id
    meses = [_tx(conn, conta, "t1", date(2026, 10, 5)), _tx(conn, conta, "t2", date(2026, 11, 5))]
    for t in meses:
        txs.set_category(conn, t, feira, "user")
    rules.upsert_rule(conn, "feira do bairro", feira, meses[0])
    categories.upsert_provider_map(conn, "Groceries", feira)

    categories.merge_categories(conn, padrao["mercado"], feira)  # antes de qualquer sync
    assert categories.default_ids(conn) == {"mercado": feira, "outros": padrao["outros"]}
    categories.merge_categories(conn, feira, padrao["outros"])  # junção em cadeia

    alvo = padrao["outros"]
    assert {txs.get_transaction(conn, t).category_id for t in meses} == {alvo}  # type: ignore[union-attr]
    assert [r.category_id for r in rules.list_rules(conn)] == [alvo]
    assert categories.user_provider_map(conn) == {"Groceries": alvo}
    assert categories.default_ids(conn) == {"mercado": alvo, "outros": alvo}
    assert [c.name for c in categories.list_categories(conn)] == ["Outros"]
    for origem, destino in ((de_b.id, alvo), (alvo, feira)):  # de outro usuário; arquivada
        with pytest.raises(LookupError):
            categories.merge_categories(conn, origem, destino)
    as_app(B)
    assert [c.id for c in categories.list_categories(conn)] == [de_b.id]
    assert categories.user_provider_map(conn) == {"Groceries": de_b.id}
    as_app(None)
    assert conn.execute(
        "select category_name from provider_category_map where user_id is null"
    ).fetchall() == [("Alimentação",)]


def test_regra_por_estabelecimento(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    x, y = (categories.create_category(conn, n).id for n in ("X", "Y"))
    r1 = rules.upsert_rule(conn, "loja", x, None)
    r2 = rules.upsert_rule(conn, "loja", y, None)
    assert (r2.id, r2.category_id) == (r1.id, y)
    as_app(B)
    assert rules.list_rules(conn) == []


def test_alerta_reservado_uma_vez(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    assert alerts.record_alert(conn, "connection_error", "c1:2026-12-01T00:00:00+00:00")
    assert not alerts.record_alert(conn, "connection_error", "c1:2026-12-01T00:00:00+00:00")
    assert alerts.record_alert(conn, "connection_error", "c1:2026-12-02T00:00:00+00:00")
    as_app(B)  # a chave é por usuário
    assert alerts.record_alert(conn, "connection_error", "c1:2026-12-01T00:00:00+00:00")


def test_rodadas_so_com_contagens(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(None)  # como em system_session
    run = sync_runs.start_run(conn)
    with pytest.raises(TypeError):
        sync_runs.finish_run(conn, run, "ok", {"descricao": "PADARIA"})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        sync_runs.finish_run(conn, run, "ok", {"ok": True})
    sync_runs.finish_run(conn, run, "ok", {"transactions": 3})
    row = conn.execute(
        "select status, stats, finished_at is not null from sync_runs where id = %s", (run,)
    ).fetchone()
    assert row == ("ok", {"transactions": 3}, True)
