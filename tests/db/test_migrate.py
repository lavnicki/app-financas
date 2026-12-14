"""A-T2a: aplicador de migrações (`finapp.db.migrate`) e `finapp migrate`."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from finapp import cli
from finapp.db import migrate
from finapp.db.migrate import MissingParameterError, apply


def _sql(tmp_path: Path, nome: str, texto: str = "select 1;") -> None:
    (tmp_path / nome).write_text(texto, encoding="utf-8")


def test_list_migrations_em_ordem_e_so_no_padrao(tmp_path: Path) -> None:
    nomes = ["0003_ok.sql", "0002_AddIndex.sql", "0001_create-table.sql", "leia-me.txt", "1_x.sql"]
    for nome in nomes:
        _sql(tmp_path, nome)
    assert [p.name for p in migrate.list_migrations(tmp_path)] == sorted(nomes[:3])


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


# ---------------------------------------------------------------- com banco


@pytest.fixture
def schema(db_url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("drop schema if exists mig_teste cascade; create schema mig_teste")
        c.execute("set search_path = mig_teste")
        yield c
        c.execute("drop schema mig_teste cascade")


def test_aplica_do_zero_e_reaplicar_nao_faz_nada(
    schema: psycopg.Connection, tmp_path: Path
) -> None:
    _sql(tmp_path, "0000_a.sql", "create table t_a (x int);")
    _sql(tmp_path, "0001_b.sql", "create table t_b (senha text); insert into t_b values (:'p');")
    assert apply(schema, tmp_path, {"p": "fictícia"}) == ["0000", "0001"]
    assert apply(schema, tmp_path, {}) == []
    assert schema.execute("select senha from t_b").fetchall() == [("fictícia",)]
    _sql(tmp_path, "0002_c.sql", "create table t_c (x int);")
    assert apply(schema, tmp_path, {}) == ["0002"]
    versoes = schema.execute("select version from schema_migrations order by 1").fetchall()
    assert versoes == [("0000",), ("0001",), ("0002",)]


def test_migracao_com_erro_nao_e_registrada(schema: psycopg.Connection, tmp_path: Path) -> None:
    _sql(tmp_path, "0000_ok.sql", "create table t_ok (x int);")
    _sql(tmp_path, "0001_ruim.sql", "create table t_parcial (x int); select 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        apply(schema, tmp_path, {})
    tabelas = schema.execute(
        "select table_name from information_schema.tables where table_schema = 'mig_teste'"
    ).fetchall()
    assert sorted(t[0] for t in tabelas) == ["schema_migrations", "t_ok"]
    assert schema.execute("select version from schema_migrations").fetchall() == [("0000",)]


def test_apply_exige_autocommit(db_url: str, tmp_path: Path) -> None:
    with psycopg.connect(db_url) as c, pytest.raises(ValueError, match="autocommit"):
        apply(c, tmp_path)


def test_execucoes_simultaneas_aplicam_cada_migracao_uma_vez(db_url: str, tmp_path: Path) -> None:
    _sql(tmp_path, "0000_a.sql", "select pg_sleep(0.3); create table t_a (x int);")
    _sql(tmp_path, "0001_b.sql", "create table t_b (x int);")
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("drop schema if exists mig_par cascade; create schema mig_par")
    barreira = threading.Barrier(2)

    def rodar() -> list[str]:
        with psycopg.connect(db_url, autocommit=True, options="-c search_path=mig_par") as c:
            barreira.wait()
            return apply(c, tmp_path, {})

    with ThreadPoolExecutor(2) as pool:
        resultados = list(pool.map(lambda _: rodar(), range(2)))
    with psycopg.connect(db_url, autocommit=True) as c:
        versoes = c.execute("select version from mig_par.schema_migrations order by 1").fetchall()
        c.execute("drop schema mig_par cascade")
    assert sorted(resultados[0] + resultados[1]) == ["0000", "0001"]
    assert versoes == [("0000",), ("0001",)]


def test_sessao_trocada_entre_migracoes(schema: psycopg.Connection, tmp_path: Path) -> None:
    """Pooler trocando a sessão: um DEALLOCATE dentro de DO, que o psycopg não enxerga."""
    for n in range(8):
        corpo = (
            "do $$ begin execute 'deallocate all'; end $$;"
            if n == 5
            else f"create table t_{n} (x int);"
        )
        _sql(tmp_path, f"{n:04d}_m.sql", corpo)
    assert apply(schema, tmp_path, {}) == [f"{n:04d}" for n in range(8)]


def test_cli_migrate_de_verdade(
    db_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", db_url)
    monkeypatch.setenv("FINAPP_ENV", "test")
    monkeypatch.delenv("FINAPP_APP_DB_PASSWORD", raising=False)
    assert cli.main(["migrate"]) == 0
    assert cli.main(["migrate"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "finapp migrate: nada a aplicar"


MARCADOR = "marcador-ficticio-123"


@pytest.mark.parametrize("caso", ["sql_com_erro", "url_malformada", "sem_db_url", "sem_senha"])
def test_cli_migrate_erro_nao_vaza_valores(
    caso: str,
    db_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    erro = "" if caso == "sem_senha" else ", coluna_inexistente"  # sem_senha: SQL válido
    _sql(tmp_path, "9000_x.sql", f"select :'app_password'::text{erro};")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)
    monkeypatch.setenv("FINAPP_APP_DB_PASSWORD", MARCADOR)
    monkeypatch.setenv("FINAPP_RESEND_API_KEY", MARCADOR)
    if caso == "sem_senha":  # fora de `test`, a migração pendente exige a senha
        monkeypatch.setenv("FINAPP_ENV", "prod")
        monkeypatch.delenv("FINAPP_APP_DB_PASSWORD")
    urls = {
        "sql_com_erro": db_url,
        "sem_senha": db_url,
        "url_malformada": f"postgresql://u:{MARCADOR}@h:porta/db",
    }
    if caso in urls:
        monkeypatch.setenv("FINAPP_DB_URL", urls[caso])
    else:
        monkeypatch.delenv("FINAPP_DB_URL", raising=False)
    assert cli.main(["migrate"]) == 1
    saida = capsys.readouterr()
    assert MARCADOR not in saida.out + saida.err
    assert "finapp migrate:" in saida.err
    assert ("FINAPP_APP_DB_PASSWORD" in saida.err) == (caso == "sem_senha")
