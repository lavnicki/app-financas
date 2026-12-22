"""`finapp dev` de ponta a ponta no banco, com o uvicorn trocado por um espião (#256)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from finapp import cli
from finapp.db import close_pool
from finapp.web import deps


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # FINAPP_ENV começa ausente e é restaurado ao fim (o `main` o grava em os.environ).
    monkeypatch.setenv("FINAPP_ENV", "x")
    monkeypatch.delenv("FINAPP_ENV")
    monkeypatch.delenv("FINAPP_APP_DB_PASSWORD", raising=False)
    deps.app_settings.cache_clear()
    yield
    deps.app_settings.cache_clear()
    close_pool()


def _como_url(conninfo: str) -> str:
    """A fixture dá conninfo `chave=valor`; o `main` lê `FINAPP_DB_URL` como URL."""
    p = conninfo_to_dict(conninfo)
    return f"postgresql://{p['user']}:{p['password']}@{p['host']}:{p['port']}/{p['dbname']}"


def _count(url: str, tabela: str) -> int:
    with psycopg.connect(url) as c:
        row = c.execute(f"select count(*) from {tabela}").fetchone()
    assert row is not None
    return int(row[0])


def test_main_dev_semeia_o_banco_e_sobe_o_uvicorn_uma_vez(
    monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    chamadas: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: chamadas.append((a, k)))
    monkeypatch.setenv("FINAPP_DB_URL", _como_url(db_url))

    assert cli.main(["dev"]) == 0

    assert len(chamadas) == 1
    assert chamadas[0][1] == {"host": cli.DEV_HOST, "port": cli.DEV_PORT}
    assert os.environ["FINAPP_ENV"] == "dev"
    with psycopg.connect(db_url) as c:
        row = c.execute("select count(*) from users where email = %s", (cli.DEV_EMAIL,)).fetchone()
    assert row == (1,)
    assert _count(db_url, "connections") == 1
    assert _count(db_url, "transactions") > 0


def test_main_dev_com_url_remota_sai_sem_uvicorn_e_sem_tocar_no_banco(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    chamadas: list[Any] = []
    conexoes: list[Any] = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: chamadas.append(a))
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: conexoes.append(a))
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@db.example.com:5432/finapp")

    assert cli.main(["dev"]) == 1

    assert chamadas == []
    assert conexoes == []
    assert "localhost" in capsys.readouterr().err
