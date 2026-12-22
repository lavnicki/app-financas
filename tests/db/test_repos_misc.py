"""A-T3f: regras, alertas e rodadas de sincronização, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from finapp.db.repos import accounts, alerts, categories, connections, rules, sync_runs
from finapp.db.repos import transactions as txs

A = uuid.UUID("00000000-0000-4000-8000-0000000000a6")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b6")

AsApp = Callable[[uuid.UUID | None], None]


@pytest.fixture(autouse=True)
def dois_usuarios(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )


def test_regra_por_estabelecimento(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    x, y = (categories.create_category(conn, n).id for n in ("X", "Y"))
    cx = connections.upsert_connection(conn, "item", None, "UPDATED")
    conta = accounts.upsert_account(conn, cx.id, "acc", "checking", None, None, None, None).id
    t1, t2 = (
        txs.upsert_transaction(
            conn,
            conta,
            txs.TxIn(
                provider_tx_id=pid,
                date=date(2026, 11, 2),
                amount=Decimal("-1"),
                description=None,
                provider_category=None,
                status="posted",
            ),
        ).id
        for pid in ("t1", "t2")
    )
    r1 = rules.upsert_rule(conn, "loja", x, t1)
    r2 = rules.upsert_rule(conn, "loja", y, t2)
    assert (r2.id, r2.category_id, r1.source_tx_id, r2.source_tx_id) == (r1.id, y, t1, t2)
    ativa = rules.upsert_rule(conn, "feira", x, None)
    assert categories.archive_category(conn, y)  # categoria arquivada: a regra fica sem efeito
    assert rules.list_rules(conn) == [ativa]
    guardada = "select category_id, source_tx_id from category_rules where merchant_norm = 'loja'"
    assert conn.execute(guardada).fetchall() == [(y, t2)]  # guardada, só sem efeito
    as_app(B)  # não vê as regras de A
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
    with pytest.raises(ValueError, match="negativa"):
        sync_runs.finish_run(conn, run, "ok", {"transactions": -1})
    aberta = "select finished_at is null from sync_runs where id = %s"
    assert conn.execute(aberta, (run,)).fetchone() == (True,)
    sync_runs.finish_run(conn, run, "ok", {"transactions": 0})
    sync_runs.finish_run(conn, run, "ok", {"transactions": 3})
    row = conn.execute(
        "select status, stats, finished_at is not null from sync_runs where id = %s", (run,)
    ).fetchone()
    assert row == ("ok", {"transactions": 3}, True)


def test_rodadas_recusadas_na_sessao_do_usuario(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(None)
    run = sync_runs.start_run(conn)
    as_app(A)  # `user_session`: com `app.user_id`
    with pytest.raises(PermissionError):
        sync_runs.start_run(conn)
    with pytest.raises(PermissionError):
        sync_runs.finish_run(conn, run, "ok", {"transactions": 1})
    row = conn.execute("select count(*), bool_and(finished_at is null) from sync_runs").fetchone()
    assert row == (1, True)
