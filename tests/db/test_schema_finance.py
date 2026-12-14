"""A-T2d: migração 0002 (transações, faturas, categorias, alertas, sync) com RLS."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal

import psycopg
import pytest
from psycopg import sql

AsApp = Callable[[uuid.UUID | None], None]
COM_USER_ID = [
    "bills",
    "loans",
    "categories",
    "transactions",
    "provider_category_map",
    "category_rules",
    "alert_log",
]
E1 = sorted([*COM_USER_ID, "sync_runs", "users", "connections", "accounts", "raw_records"])


def _usuario(conn: psycopg.Connection, email: str) -> uuid.UUID:
    row = conn.execute(
        "insert into users (email, role) values (%s, 'owner') returning id", [email]
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def _conta(conn: psycopg.Connection, dono: uuid.UUID) -> uuid.UUID:
    row = conn.execute(
        "with c as (insert into connections (user_id, provider_item_id, status)"
        " values (%s, 'it', 'ok') returning id, user_id)"
        " insert into accounts (user_id, connection_id, provider_account_id, kind)"
        " select user_id, id, 'acc', 'checking' from c returning id",
        [dono],
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def test_tabelas_da_e1_e_nada_de_e2_e3(conn: psycopg.Connection) -> None:
    rows = conn.execute(
        "select tablename, tableowner from pg_tables"
        " where schemaname = 'public' and tablename <> 'schema_migrations'"
    ).fetchall()
    assert sorted(r[0] for r in rows) == E1
    assert {r[1] for r in rows} == {"finapp_migrator"}


@pytest.mark.parametrize("tabela", COM_USER_ID)
def test_rls_forcado_com_p_owner(conn: psycopg.Connection, tabela: str) -> None:
    rls = conn.execute(
        "select relrowsecurity, relforcerowsecurity from pg_class where oid = %s::regclass",
        [f"public.{tabela}"],
    ).fetchone()
    assert rls == (True, True)
    pol = conn.execute(
        "select cmd, qual, with_check from pg_policies"
        " where schemaname = 'public' and tablename = %s and policyname = 'p_owner'",
        [tabela],
    ).fetchone()
    assert pol is not None
    assert pol[0] == "ALL"
    assert "current_setting('app.user_id'" in pol[1]
    assert "current_setting('app.user_id'" in pol[2]


def test_toda_tabela_com_user_id_tem_rls_forcado(conn: psycopg.Connection) -> None:
    """Pega tabela nova esquecida: coluna `user_id` sem RLS forçado."""
    rows = conn.execute(
        "select c.relname from pg_class c join pg_attribute a on a.attrelid = c.oid"
        " join pg_namespace n on n.oid = c.relnamespace"
        " where n.nspname = 'public' and c.relkind = 'r' and a.attname = 'user_id'"
        " and not (c.relrowsecurity and c.relforcerowsecurity)"
    ).fetchall()
    assert rows == []


def test_sync_runs_sem_rls_e_app_nao_apaga(conn: psycopg.Connection, as_app: AsApp) -> None:
    rls = conn.execute(
        "select relrowsecurity from pg_class where oid = 'public.sync_runs'::regclass"
    ).fetchone()
    assert rls == (False,)
    as_app(None)
    conn.execute("insert into sync_runs (status) values ('running')")
    conn.execute("update sync_runs set status = 'ok', finished_at = now()")
    assert conn.execute("select count(*) from sync_runs").fetchone() == (1,)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("delete from sync_runs")


def test_isolamento_de_categorias(conn: psycopg.Connection, as_app: AsApp) -> None:
    a = _usuario(conn, "a@exemplo.test")
    b = _usuario(conn, "b@exemplo.test")
    for dono in (a, b):
        conn.execute("insert into categories (user_id, name) values (%s, 'Mercado')", [dono])
    as_app(a)
    assert conn.execute("select count(*) from categories").fetchone() == (1,)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("insert into categories (user_id, name) values (%s, 'Outra')", [b])


def test_provider_category_map_global_so_leitura(conn: psycopg.Connection, as_app: AsApp) -> None:
    a = _usuario(conn, "c@exemplo.test")
    insere = (
        "insert into provider_category_map (provider_category, category_name, user_id)"
        " values (%s, %s, %s)"
    )
    conn.execute(insere, ["Groceries", "Mercado", None])
    as_app(a)
    conn.execute(insere, ["Groceries", "Feira", a])
    assert conn.execute("select count(*) from provider_category_map").fetchone() == (2,)
    upd = conn.execute("update provider_category_map set category_name = 'X' where user_id is null")
    assert upd.rowcount == 0
    assert conn.execute("delete from provider_category_map where user_id is null").rowcount == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(insere, ["Travel", "Viagem", None])


def test_transacao_unica_e_conta_do_mesmo_usuario(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "d@exemplo.test")
    conta_a = _conta(conn, a)
    conta_b = _conta(conn, _usuario(conn, "e@exemplo.test"))
    insere = (
        "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status)"
        " values (%s, %s, 'tx-1', '2026-01-05', -10.50, 'posted')"
    )
    conn.execute(insere, [a, conta_a])
    with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
        conn.execute(insere, [a, conta_a])
    # Conta de outro usuário: a FK composta (account_id, user_id) barra.
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(insere, [a, conta_b])


def test_apagar_categoria_so_limpa_a_referencia(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "f@exemplo.test")
    conta = _conta(conn, a)
    cat = conn.execute(
        "insert into categories (user_id, name) values (%s, 'Lazer') returning id", [a]
    ).fetchone()
    assert cat is not None
    conn.execute(
        "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status,"
        " category_id) values (%s, %s, 'tx-2', '2026-01-06', -5, 'posted', %s)",
        [a, conta, cat[0]],
    )
    conn.execute("delete from categories where id = %s", [cat[0]])
    tx = conn.execute("select user_id, category_id from transactions").fetchone()
    assert tx == (a, None)


def test_categoria_e_alerta_unicos(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "g@exemplo.test")
    conn.execute("insert into categories (user_id, name) values (%s, 'Mercado')", [a])
    with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
        conn.execute("insert into categories (user_id, name) values (%s, 'MERCADO')", [a])
    alerta = "insert into alert_log (user_id, kind, dedupe_key) values (%s, 'budget_80', 'k')"
    conn.execute(alerta, [a])
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(alerta, [a])


@pytest.mark.parametrize(
    ("tabela", "chave", "valor"),
    [("bills", "provider_bill_id", "total_amount"), ("loans", "provider_loan_id", "outstanding")],
)
def test_upsert_pela_chave_do_provedor(
    conn: psycopg.Connection, as_app: AsApp, tabela: str, chave: str, valor: str
) -> None:
    a = _usuario(conn, f"{tabela}@exemplo.test")
    conta = _conta(conn, a)
    as_app(a)  # o upsert roda como o app, que precisa de INSERT e UPDATE
    upsert = sql.SQL(
        "insert into {t} (user_id, account_id, {k}, {v}) values (%s, %s, 'p-1', %s)"
        " on conflict (account_id, {k}) do update set {v} = excluded.{v}"
    ).format(t=sql.Identifier(tabela), k=sql.Identifier(chave), v=sql.Identifier(valor))
    conn.execute(upsert, [a, conta, 100])
    conn.execute(upsert, [a, conta, 250])
    linhas = conn.execute(
        sql.SQL("select {v} from {t} where user_id = %s").format(
            t=sql.Identifier(tabela), v=sql.Identifier(valor)
        ),
        [a],
    ).fetchall()
    assert linhas == [(Decimal("250.00"),)]
