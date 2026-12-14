"""A-T2a: aplicador de migrações (`finapp.db.migrate`), papéis (0000) e `finapp migrate`."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from finapp import cli
from finapp.db import migrate
from finapp.db.migrate import MIGRATIONS_DIR, MissingParameterError, apply


def _sql(tmp_path: Path, nome: str, texto: str = "select 1;") -> None:
    (tmp_path / nome).write_text(texto, encoding="utf-8")


def test_list_migrations_em_ordem_e_so_no_padrao(tmp_path: Path) -> None:
    for nome in ("0002_b.sql", "0001_a.sql", "leia-me.txt", "1_curto.sql"):
        _sql(tmp_path, nome)
    assert [p.name for p in migrate.list_migrations(tmp_path)] == ["0001_a.sql", "0002_b.sql"]
    assert migrate.list_migrations(MIGRATIONS_DIR)[0].name == "0000_roles.sql"


def test_list_migrations_rejeita_versao_repetida(tmp_path: Path) -> None:
    _sql(tmp_path, "0001_a.sql")
    _sql(tmp_path, "0001_b.sql")
    with pytest.raises(ValueError, match="0001"):
        migrate.list_migrations(tmp_path)


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [("a'b", "password 'a''b';"), (None, "password NULL;")],
)
def test_render_troca_parametro_por_literal(valor: str | None, esperado: str) -> None:
    assert migrate.render("password :'app_password';", {"app_password": valor}) == esperado


def test_render_nao_confunde_cast_nem_literal() -> None:
    texto = "select 'a'::text, ':'::text;"
    assert migrate.render(texto, {}) == texto


def test_render_sem_parametro_falha() -> None:
    with pytest.raises(MissingParameterError, match="app_password"):
        migrate.render("x :'app_password';", {})


@pytest.mark.parametrize(
    ("env", "senha", "params"),
    [
        ("dev", "senha-ficticia", {"app_password": "senha-ficticia"}),
        ("test", None, {"app_password": None}),
        # Fora de `test`, sem senha: a 0000 pendente falha no `render`.
        ("prod", None, {}),
    ],
)
def test_cli_migrate_monta_parametros(
    monkeypatch: pytest.MonkeyPatch, env: str, senha: str | None, params: dict[str, str | None]
) -> None:
    recebido: list[tuple[str, object]] = []
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u@h/db")
    monkeypatch.setenv("FINAPP_ENV", env)
    if senha is None:
        monkeypatch.delenv("FINAPP_APP_DB_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("FINAPP_APP_DB_PASSWORD", senha)
    monkeypatch.setattr(migrate, "run", lambda url, p: recebido.append((url, p)) or ["0000"])
    assert cli.main(["migrate"]) == 0
    assert recebido == [("postgresql://u@h/db", params)]


def test_cli_migrate_parametro_faltando_vira_codigo_1(monkeypatch: pytest.MonkeyPatch) -> None:
    def falha(_url: str, _p: object) -> list[str]:
        raise MissingParameterError("app_password")

    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u@h/db")
    monkeypatch.setattr(migrate, "run", falha)
    assert cli.main(["migrate"]) == 1


# ---------------------------------------------------------------- com banco


def test_aplica_do_zero_e_reaplicar_nao_faz_nada(db_url: str, migrated: list[str]) -> None:
    todas = [p.name[:4] for p in migrate.list_migrations(MIGRATIONS_DIR)]
    assert migrated == todas
    assert migrate.run(db_url, {}) == []  # sem senha: a 0000 já está registrada
    with psycopg.connect(db_url) as c:
        versoes = [r[0] for r in c.execute("select version from schema_migrations order by 1")]
    assert versoes == todas


def test_migrator_aplica_migracao_nova_depois_do_bootstrap(
    db_url: str, migrated: list[str], tmp_path: Path
) -> None:
    for p in migrate.list_migrations(MIGRATIONS_DIR):
        _sql(tmp_path, p.name, p.read_text(encoding="utf-8"))
    _sql(tmp_path, "0099_nova.sql", "create table t_nova (x int);")
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("set role finapp_migrator")  # como o job, depois do bootstrap
        assert apply(c, tmp_path, {}) == ["0099"]
        assert apply(c, tmp_path, {}) == []
        c.execute("drop table t_nova; delete from schema_migrations where version = '0099'")


def test_migracao_com_erro_nao_e_registrada(db_url: str, tmp_path: Path) -> None:
    _sql(tmp_path, "0000_ok.sql", "create table t_ok (x int);")
    _sql(tmp_path, "0001_ruim.sql", "create table t_parcial (x int); select 1/0;")
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("create schema mig_teste")
        c.execute("set search_path = mig_teste")
        with pytest.raises(psycopg.errors.DivisionByZero):
            apply(c, tmp_path, {})
        tabelas = c.execute(
            "select table_name from information_schema.tables where table_schema = 'mig_teste'"
        ).fetchall()
        versoes = c.execute("select version from mig_teste.schema_migrations").fetchall()
        c.execute("drop schema mig_teste cascade")
    assert sorted(t[0] for t in tabelas) == ["schema_migrations", "t_ok"]
    assert versoes == [("0000",)]


def test_papeis_do_app(conn: psycopg.Connection) -> None:
    app = conn.execute(
        "select rolcanlogin, rolbypassrls, rolsuper from pg_roles where rolname = 'finapp_app'"
    ).fetchone()
    assert app == (True, False, False)
    pode_criar = conn.execute(
        "select has_schema_privilege('finapp_migrator', 'public', 'CREATE')"
    ).fetchone()
    assert pode_criar == (True,)


def test_0000_revoga_grants_de_anon_e_authenticated(conn: psycopg.Connection) -> None:
    """Simula o Supabase: os papéis existem e têm grants; rodar a 0000 tira todos."""
    conn.execute("create table t_exposta (x int)")
    for papel in ("anon", "authenticated"):
        literal = sql.Literal(papel)
        conn.execute(
            sql.SQL(
                "do $$ begin if not exists (select from pg_roles where rolname = {p})"
                " then execute format('create role %I nologin', {p}); end if; end $$"
            ).format(p=literal)
        )
        conn.execute(sql.SQL("grant select on t_exposta to {}").format(sql.Identifier(papel)))
    texto = (MIGRATIONS_DIR / "0000_roles.sql").read_text(encoding="utf-8")
    conn.execute(migrate.render(texto, {"app_password": None}).encode())
    rows = conn.execute(
        "select grantee from information_schema.role_table_grants"
        " where table_schema = 'public' and grantee in ('anon', 'authenticated')"
    ).fetchall()
    assert rows == []
