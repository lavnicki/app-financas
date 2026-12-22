"""RK3: dump com o papel `finapp_backup` e restauração num banco descartável (dois usuários).

Precisa de `pg_dump` e `pg_restore` no PATH (a imagem tem; local, `postgresql-client`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from datetime import date
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from finapp import backup
from finapp.db.migrate import MIGRATIONS_DIR, apply

SENHA = "backup-fict"  # papel só do banco descartável


@pytest.fixture(autouse=True)
def _precisa_do_cliente() -> None:
    if shutil.which("pg_dump") and shutil.which("pg_restore"):
        return
    if os.environ.get("FINAPP_REQUIRE_DB") == "1":
        pytest.fail("pg_dump/pg_restore ausentes")
    pytest.skip("pg_dump/pg_restore ausentes (postgresql-client)")


def _url(base: str, **mudancas: str) -> str:
    """URL `postgresql://` (o formato do secret) a partir da URL do teste, com ajustes."""
    p = {**conninfo_to_dict(base), **mudancas}
    cred = f"{quote(str(p['user']))}:{quote(str(p['password']))}@" if p.get("password") else ""
    return f"postgresql://{cred}{p['host']}:{p['port']}/{p['dbname']}"


def _cria_papel_backup(db_url: str) -> None:
    """O mesmo que o dono faz no Supabase (infra/README.md): BYPASSRLS, só SELECT."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute(
            sql.SQL(
                "do $$ begin if not exists (select from pg_roles where rolname='finapp_backup') "
                "then create role finapp_backup login bypassrls; end if; end $$"
            )
        )
        c.execute(sql.SQL("alter role finapp_backup password {}").format(sql.Literal(SENHA)))
        c.execute(
            sql.SQL("grant connect on database {} to finapp_backup").format(
                sql.Identifier(c.info.dbname)
            )
        )
        c.execute("grant usage on schema public to finapp_backup")
        c.execute("grant select on all tables in schema public to finapp_backup")
        c.execute("grant select on all sequences in schema public to finapp_backup")


def test_dump_do_papel_de_backup_restaura_as_linhas_dos_dois_usuarios(
    db_url: str,
    migrated: list[str],
    tmp_path: Path,
) -> None:
    with psycopg.connect(db_url, autocommit=True) as c:
        for n in ("a", "b"):
            uid = uuid.uuid4()
            c.execute("insert into users (id, email) values (%s, %s)", (uid, f"{n}@exemplo.test"))
            c.execute(
                "insert into connections (user_id, provider_item_id, status) values (%s, %s, 'ok')",
                (uid, f"item-{n}"),
            )
    _cria_papel_backup(db_url)
    url_backup = _url(db_url, user="finapp_backup", password=SENHA)

    # O papel do job enxerga as linhas dos dois usuários apesar do RLS forçado (BYPASSRLS).
    with psycopg.connect(url_backup) as c:
        assert c.execute("select count(*) from connections").fetchone() == (2,)

    dump = tmp_path / "x.dump"

    def guarda(_bucket: str, _nome: str, arquivo: Path) -> None:
        shutil.copy(arquivo, dump)

    nome, tamanho = backup.run(
        url_backup,
        "bkt",
        date(2026, 3, 1),
        dict(os.environ),
        send=guarda,
    )
    assert nome == "2026-03-01.dump"
    assert tamanho > 0

    alvo = f"finapp_r_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute(sql.SQL("create database {}").format(sql.Identifier(alvo)))
    try:
        url_alvo = _url(db_url, dbname=alvo)
        # Procedimento de docs/backup.md: migrate (schema, RLS, grants) e só então os dados.
        with psycopg.connect(url_alvo, autocommit=True) as c:
            apply(c, MIGRATIONS_DIR, {"app_password": None})
        env = {**os.environ, **backup.pg_env(url_alvo)}
        # Sem a schema_migrations (o migrate já a preencheu): lista do dump sem essa entrada.
        indice = subprocess.run(
            ["pg_restore", "--list", str(dump)], capture_output=True, text=True, check=True
        ).stdout
        lista = tmp_path / "lista.txt"
        lista.write_text(
            "\n".join(x for x in indice.splitlines() if "schema_migrations" not in x) + "\n",
            encoding="utf-8",
        )
        res = subprocess.run(
            [
                "pg_restore",
                "--data-only",
                "--disable-triggers",
                "--no-owner",
                "--use-list",
                str(lista),
                "--dbname",
                alvo,
                str(dump),
            ],
            env=env,
            capture_output=True,
            check=False,
        )
        # Cliente mais novo que o servidor local (pg_dump 17 -> Postgres 16) emite `SET`s que o
        # servidor recusa: o `pg_restore` segue e sai com 1. O que vale é o dado restaurado.
        assert res.returncode in (0, 1)
        if res.returncode == 1:
            _so_erros_esperados(res.stderr.decode("utf-8", "replace"))
        with psycopg.connect(url_alvo) as c:
            emails = {r[0] for r in c.execute("select email from users")}
            itens = {r[0] for r in c.execute("select provider_item_id from connections")}
        assert {"a@exemplo.test", "b@exemplo.test"} <= emails
        assert {"item-a", "item-b"} <= itens
    finally:
        with psycopg.connect(db_url, autocommit=True) as c:
            c.execute(
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(alvo))
            )


def _so_erros_esperados(stderr: str) -> None:
    """Com rc 1, só os `SET` de parâmetros que o servidor mais antigo não conhece são aceitos."""
    linhas = stderr.splitlines()
    assert any('unrecognized configuration parameter "transaction_timeout"' in x for x in linhas), (
        stderr
    )
    for linha in linhas:
        if "ERROR:" in linha:
            assert 'unrecognized configuration parameter "transaction_timeout"' in linha, linha
        elif "Command was:" in linha:
            assert "Command was: SET transaction_timeout" in linha, linha
        else:
            assert linha.startswith("pg_restore: "), linha
            assert "could not execute query" in linha or "errors ignored on restore" in linha, linha
