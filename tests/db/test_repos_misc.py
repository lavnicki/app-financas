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


def test_ensure_categories_idempotente(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    ids = categories.ensure_categories(conn, ["Mercado", "Lazer"], is_default=True)
    assert categories.ensure_categories(conn, ["mercado", "LAZER"], is_default=True) == {
        "mercado": ids["Mercado"],
        "LAZER": ids["Lazer"],
    }
    assert [c.name for c in categories.list_categories(conn)] == ["Lazer", "Mercado"]
    with pytest.raises(psycopg.errors.UniqueViolation):
        categories.create_category(conn, "MERCADO")


def test_categorias_padrao_uma_vez(conn: psycopg.Connection, as_app: AsApp) -> None:
    padrao = {"mercado": "Mercado", "outros": "Outros"}
    as_app(A)
    assert categories.ensure_defaults(conn, padrao)
    ids = categories.default_ids(conn)
    assert categories.rename_category(conn, ids["mercado"], "Supermercado")
    assert not categories.ensure_defaults(conn, padrao)
    assert [c.name for c in categories.list_categories(conn)] == ["Outros", "Supermercado"]
    assert categories.default_ids(conn) == ids  # a renomeada é achada pela chave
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


def test_mapa_do_usuario_vence_o_global(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    assert categories.provider_map(conn) == {"Food": "Alimentação"}
    categories.upsert_provider_map(conn, "Food", "Mercado")
    categories.upsert_provider_map(conn, "Food", "Restaurante")
    assert categories.provider_map(conn) == {"Food": "Restaurante"}
    as_app(B)
    assert categories.provider_map(conn) == {"Food": "Alimentação"}


def test_juntar_categorias(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(B)  # B tem uma categoria com o mesmo nome: não pode ser tocada
    de_b = categories.create_category(conn, "Feira")
    categories.upsert_provider_map(conn, "Groceries", "Feira")
    as_app(A)
    ids = categories.ensure_categories(conn, ["Feira", "Mercado"], is_default=False)
    feira, mercado = ids["Feira"], ids["Mercado"]
    cx = connections.upsert_connection(conn, "item", None, "UPDATED", None)
    conta = accounts.upsert_account(conn, cx.id, "acc", "checking", None, None, None, None).id
    meses = [_tx(conn, conta, "t1", date(2026, 10, 5)), _tx(conn, conta, "t2", date(2026, 11, 5))]
    for t in meses:
        txs.set_category(conn, t, feira, "user")
    rules.upsert_rule(conn, "feira do bairro", feira, meses[0])
    categories.upsert_provider_map(conn, "Groceries", "Feira")

    categories.merge_categories(conn, feira, mercado)

    assert {txs.get_transaction(conn, t).category_id for t in meses} == {mercado}  # type: ignore[union-attr]
    assert [r.category_id for r in rules.list_rules(conn)] == [mercado]
    assert categories.provider_map(conn) == {"Food": "Alimentação", "Groceries": "Mercado"}
    assert [c.name for c in categories.list_categories(conn)] == ["Mercado"]
    with pytest.raises(LookupError):
        categories.merge_categories(conn, de_b.id, mercado)
    as_app(B)
    assert [c.id for c in categories.list_categories(conn)] == [de_b.id]
    assert categories.provider_map(conn)["Groceries"] == "Feira"
    as_app(None)
    assert conn.execute(
        "select category_name from provider_category_map where user_id is null"
    ).fetchall() == [("Alimentação",)]


def test_regra_por_estabelecimento(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    ids = categories.ensure_categories(conn, ["X", "Y"], is_default=False)
    r1 = rules.upsert_rule(conn, "loja", ids["X"], None)
    r2 = rules.upsert_rule(conn, "loja", ids["Y"], None)
    assert (r2.id, r2.category_id) == (r1.id, ids["Y"])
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
