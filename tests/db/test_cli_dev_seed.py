"""`finapp dev` num banco vazio, sem a fixture `migrated` (A-T29)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from finapp import cli
from finapp.db import close_pool, system_session, user_session
from finapp.web import deps

DEV = {"X-Dev-User": cli.DEV_EMAIL}


@pytest.fixture(autouse=True)
def _ambiente_dev(monkeypatch: pytest.MonkeyPatch, db_url: str) -> Iterator[None]:
    monkeypatch.setenv("FINAPP_ENV", "dev")
    monkeypatch.setenv("FINAPP_DB_URL", db_url)
    monkeypatch.delenv("FINAPP_APP_DB_PASSWORD", raising=False)
    deps.app_settings.cache_clear()
    yield
    deps.app_settings.cache_clear()
    close_pool()


def _count(url: str, tabela: str) -> int:
    with psycopg.connect(url) as c:
        row = c.execute(f"select count(*) from {tabela}").fetchone()
    assert row is not None
    return int(row[0])


def test_dev_em_banco_vazio_semeia_e_nao_duplica(
    monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    papeis: list[str] = []
    from finapp.sync import runner

    real = runner.run

    def espiao(*a: Any, **k: Any) -> Any:
        with system_session() as conn:
            row = conn.execute("select current_user").fetchone()
        assert row is not None
        papeis.append(row[0])
        return real(*a, **k)

    monkeypatch.setattr("finapp.sync.runner.run", espiao)
    user_id = cli._dev_setup(db_url)
    contagens = {t: _count(db_url, t) for t in ("users", "connections", "accounts", "transactions")}
    assert (contagens["users"], contagens["connections"]) == (1, 1)
    assert min(contagens["accounts"], contagens["transactions"]) > 0
    assert cli._dev_setup(db_url) == user_id  # 2ª execução
    assert {t: _count(db_url, t) for t in contagens} == contagens
    meses = _count(db_url, "(select distinct date_trunc('month', date) from transactions) m")
    assert meses >= 2
    assert papeis == ["finapp_sync", "finapp_sync"]


def test_web_abre_inicio_como_finapp_app_e_isola_usuarios(db_url: str) -> None:
    cli._dev_setup(db_url)
    with psycopg.connect(db_url, autocommit=True) as c:
        row = c.execute(
            "insert into users (email) values ('outro@example.com') returning id"
        ).fetchone()
    assert row is not None
    outro = row[0]
    with TestClient(cli._dev_app(db_url)) as client:  # type: ignore[arg-type]
        with system_session() as conn:
            row = conn.execute("select current_user").fetchone()
        assert row == ("finapp_app",)
        resp = client.get("/", headers=DEV, follow_redirects=False)
        assert (resp.status_code, resp.headers["location"]) == (303, "/inicio")
        pagina = client.get("/inicio", headers=DEV)
        assert pagina.status_code == 200
        assert "Conta Corrente Exemplo" in pagina.text
        with user_session(outro) as conn:
            row = conn.execute("select count(*) from transactions").fetchone()
        assert row == (0,)
        vazio = client.get("/inicio", headers={"X-Dev-User": "outro@example.com"})
        assert "Conta Corrente Exemplo" not in vazio.text
