"""Rota /categorias com Postgres e RLS (follow-up #150): criar com nome repetido dá 409."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.db import close_pool, init_pool
from finapp.web import deps

USER = uuid.UUID("00000000-0000-4000-8000-0000000000c1")


@pytest.fixture
def web(db_url: str, migrated: list[str]) -> Iterator[str]:
    init_pool(db_url, local_role="finapp_app")
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("delete from users where id = %s", (USER,))
        c.execute("insert into users (id, email) values (%s, 'c@example.com')", (USER,))
    main.app.dependency_overrides[deps.app_settings] = lambda: Settings(env="test", db_url=db_url)
    main.app.dependency_overrides[deps.current_user] = lambda: deps.CurrentUser(id=USER)
    yield db_url
    main.app.dependency_overrides.clear()
    close_pool()


def _nomes(db_url: str) -> list[str]:
    with psycopg.connect(db_url) as c:
        rows = c.execute(
            "select name from categories where user_id = %s and not is_default order by name",
            (USER,),
        ).fetchall()
    return [r[0] for r in rows]


def _post(client: TestClient, url: str, **form: str) -> Any:
    return client.post(url, data=form)


def test_nome_repetido_sem_caixa_e_409_e_a_sessao_continua(web: str) -> None:
    client = TestClient(main.app, follow_redirects=False)
    assert _post(client, "/categorias", name="Hobby").status_code == 303
    r = _post(client, "/categorias", name="HOBBY")
    assert r.status_code == 409
    assert "Já existe" in r.text
    # Operação válida em seguida na mesma rota (nova transação) funciona.
    assert _post(client, "/categorias", name="Oficina").status_code == 303
    assert _nomes(web) == ["Hobby", "Oficina"]
    # Renomear para um nome existente também é 409 e não deixa efeito.
    with psycopg.connect(web) as c:
        id_oficina = c.execute(
            "select id from categories where name = 'Oficina' and user_id = %s", (USER,)
        ).fetchone()[0]  # type: ignore[index]
    assert _post(client, f"/categorias/{id_oficina}/renomear", name="hobby").status_code == 409
    assert _post(client, f"/categorias/{id_oficina}/renomear", name="Passeio").status_code == 303
    assert _nomes(web) == ["Hobby", "Passeio"]
