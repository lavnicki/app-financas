"""A-T2b: papéis do Postgres (migração 0000) e bootstrap com administrador não superusuário."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from finapp.db import migrate
from finapp.db.migrate import MIGRATIONS_DIR, apply

SENHA = "senha-ficticia-de-teste"


def _0000(valor: str | None) -> bytes:
    texto = (MIGRATIONS_DIR / "0000_roles.sql").read_text(encoding="utf-8")
    return migrate.render(texto, {"app_password": valor}).encode()


def test_papeis_e_dono_da_schema_migrations(conn: psycopg.Connection) -> None:
    rows = conn.execute(
        "select rolname, rolcanlogin, rolbypassrls, rolsuper from pg_roles"
        " where rolname in ('finapp_app', 'finapp_migrator') order by 1"
    ).fetchall()
    assert rows == [("finapp_app", True, False, False), ("finapp_migrator", True, False, False)]
    assert conn.execute(
        "select has_schema_privilege('finapp_migrator', 'public', 'CREATE'),"
        " (select tableowner from pg_tables where tablename = 'schema_migrations'),"
        " exists (select from pg_extension where extname = 'citext')"
    ).fetchone() == (True, "finapp_migrator", True)


def test_reaplicar_sem_senha_nao_faz_nada(db_url: str, migrated: list[str]) -> None:
    assert migrated[0] == "0000"
    assert migrate.run(db_url, {}) == []


def test_senha_aparece_uma_vez_no_sql() -> None:
    assert _0000(SENHA).decode().count(SENHA) == 1


def test_senha_nula_nao_altera_a_senha(conn: psycopg.Connection) -> None:
    """Tudo na transação do teste (desfeita no fim): a senha é fictícia, nunca a do ambiente."""

    def hash_ficticio() -> object:
        row = conn.execute("select rolpassword from pg_authid where rolname = 'finapp_app'")
        return row.fetchone()

    conn.execute(sql.SQL("alter role finapp_app password {}").format(sql.Literal(SENHA)))
    com_senha = hash_ficticio()
    assert com_senha not in (None, (None,))
    conn.execute(_0000(None))
    assert hash_ficticio() == com_senha
    conn.execute(_0000(SENHA + "-2"))
    assert hash_ficticio() != com_senha


def test_0000_revoga_grants_de_anon_e_authenticated(conn: psycopg.Connection) -> None:
    """Simula o Supabase: os papéis existem e têm grants; rodar a 0000 tira todos."""
    conn.execute("create table t_exposta (x int); create sequence s_exposta")
    conn.execute("create function f_exposta() returns int language sql as 'select 1'")
    for papel in ("anon", "authenticated"):
        conn.execute(
            sql.SQL(
                "do $$ begin if not exists (select from pg_roles where rolname = {p})"
                " then execute format('create role %I nologin', {p}); end if; end $$"
            ).format(p=sql.Literal(papel))
        )
        alvo = sql.Identifier(papel)
        conn.execute(sql.SQL("grant select on t_exposta to {}").format(alvo))
        conn.execute(sql.SQL("grant usage on sequence s_exposta to {}").format(alvo))
        conn.execute(sql.SQL("grant execute on function f_exposta() to {}").format(alvo))
        conn.execute(sql.SQL("grant usage on schema public to {}").format(alvo))
    conn.execute(_0000(None))
    for objeto in ("t_exposta", "s_exposta", "f_exposta", "public"):
        acl = conn.execute(
            "select coalesce(string_agg(a::text, ','), '') from ("
            " select unnest(relacl) a from pg_class where relname = %(o)s"
            " union all select unnest(proacl) from pg_proc where proname = %(o)s"
            " union all select unnest(nspacl) from pg_namespace where nspname = %(o)s) x",
            {"o": objeto},
        ).fetchone()
        assert acl is not None
        assert "anon=" not in acl[0]
        assert "authenticated=" not in acl[0]


def test_bootstrap_por_admin_nao_superusuario(migrated: list[str], tmp_path: Path) -> None:
    """Perfil do Supabase: o admin tem CREATEROLE e, como criador dos papéis no Postgres 16,
    só ADMIN sobre o migrator (sem SET nem INHERIT). Depois do bootstrap, o migrator aplica
    uma migração nova e, rodado de novo, não faz nada."""
    admin_url = os.environ.get("FINAPP_DB_URL", "postgresql://finapp:finapp@localhost:5433/finapp")
    sufixo = uuid.uuid4().hex[:8]
    papel, banco = f"boot_admin_{sufixo}", f"finapp_boot_{sufixo}"
    with psycopg.connect(admin_url, autocommit=True) as su:
        if su.info.server_version < 160000:
            pytest.skip("cenário de membership do Postgres 16+")
        su.execute(
            sql.SQL("create role {} login createrole password {}").format(
                sql.Identifier(papel), sql.Literal(SENHA)
            )
        )
        try:
            su.execute(
                sql.SQL(
                    "grant finapp_migrator to {} with admin true, inherit false, set false"
                ).format(sql.Identifier(papel))
            )
            su.execute(
                sql.SQL("create database {} owner {}").format(*map(sql.Identifier, (banco, papel)))
            )
            # Como no Supabase: citext já instalado em `extensions` (do admin), sem USAGE público.
            ext = make_conninfo(**(conninfo_to_dict(admin_url) | {"dbname": banco}))
            with psycopg.connect(ext, autocommit=True) as c:
                c.execute(
                    sql.SQL("create schema extensions authorization {}").format(
                        sql.Identifier(papel)
                    )
                )
                c.execute("create extension citext schema extensions")
                c.execute(
                    sql.SQL("alter database {} set search_path = public, extensions").format(
                        sql.Identifier(banco)
                    )
                )
            partes = conninfo_to_dict(admin_url) | {
                "user": papel,
                "password": SENHA,
                "dbname": banco,
            }
            for p in migrate.list_migrations(MIGRATIONS_DIR):
                (tmp_path / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
            # Na mesma chamada do bootstrap: depois de transferir a `schema_migrations`, o admin
            # ainda registra a migração seguinte (precisa de INHERIT, não só de SET).
            (tmp_path / "9998_sintetica.sql").write_text("select 1;", "utf-8")
            with psycopg.connect(make_conninfo(**partes), autocommit=True) as c:
                assert apply(c, tmp_path, {"app_password": None}) == [*migrated, "9998"]
                assert c.execute(
                    "select has_schema_privilege('finapp_app', 'extensions', 'USAGE'),"
                    " has_schema_privilege('finapp_migrator', 'extensions', 'USAGE')"
                ).fetchone() == (True, True)
                (tmp_path / "9999_nova.sql").write_text("create table t_nova (x int);", "utf-8")
                c.execute("set role finapp_migrator")  # como o job, depois do bootstrap
                assert apply(c, tmp_path, {}) == ["9999"]
                assert apply(c, tmp_path, {}) == []
                assert c.execute(
                    "select tableowner from pg_tables where tablename = 't_nova'"
                ).fetchone() == ("finapp_migrator",)
        finally:
            su.execute(
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(banco))
            )
            su.execute(sql.SQL("drop role if exists {}").format(sql.Identifier(papel)))
