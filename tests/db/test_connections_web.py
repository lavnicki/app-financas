"""POST /conexoes com Postgres e RLS (A-T20b; R19): só o item do próprio usuário é cadastrado."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.db import close_pool, init_pool, user_session
from finapp.providers.base import ProviderItem
from finapp.providers.fake import FakeProvider
from finapp.providers.pluggy import PluggyError
from finapp.web import deps
from finapp.web.routes import connections as rota

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
USER_A = uuid.UUID("00000000-0000-4000-8000-0000000000a1")  # clientUserId da fixture
ITEM = "item-exemplo-1"


@pytest.fixture
def web(db_url: str, migrated: list[str]) -> Iterator[Any]:
    init_pool(db_url, local_role="finapp_app")
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("delete from users where id = %s", (USER_A,))
        c.execute("insert into users (id, email) values (%s, 'a@example.com')", (USER_A,))
    main.app.dependency_overrides[deps.app_settings] = lambda: Settings(env="test", db_url=db_url)
    yield db_url
    main.app.dependency_overrides.clear()
    close_pool()


def _como(user: uuid.UUID, provedor: Any) -> TestClient:
    main.app.dependency_overrides[deps.current_user] = lambda: deps.CurrentUser(id=user)
    main.app.dependency_overrides[rota.get_provider] = lambda: provedor
    return TestClient(main.app)


def _contagem(db_url: str, user: uuid.UUID = USER_A) -> int:
    """Conexões do usuário (não de todos: o banco é por módulo)."""
    with psycopg.connect(db_url) as c:
        linha = c.execute("select count(*) from connections where user_id = %s", (user,)).fetchone()
    assert linha
    return int(linha[0])


class ProvedorDeTeste:
    """Provedor de teste: devolve o item pronto ou levanta o erro."""

    def __init__(self, item: ProviderItem | Exception) -> None:
        self.item = item

    def get_item(self, item_id: str) -> ProviderItem:
        if isinstance(self.item, Exception):
            raise self.item
        return self.item


def test_cadastra_item_do_proprio_usuario(web: str) -> None:
    r = _como(USER_A, FakeProvider(FIXTURES)).post("/conexoes", data={"itemId": ITEM})
    assert r.status_code == 201
    with user_session(USER_A) as conn:
        linhas = conn.execute("select provider_item_id, institution from connections").fetchall()
    assert linhas == [(ITEM, "Banco Exemplo")]
    page = _como(USER_A, FakeProvider(FIXTURES)).get("/conexoes")
    assert "Banco Exemplo" in page.text


def test_item_de_outro_usuario_da_403(web: str) -> None:
    outro = uuid.uuid4()
    with psycopg.connect(web, autocommit=True) as c:
        c.execute("insert into users (id, email) values (%s, 'b@example.com')", (outro,))
    r = _como(outro, FakeProvider(FIXTURES)).post("/conexoes", data={"itemId": ITEM})
    assert r.status_code == 403
    assert ITEM not in r.text
    assert _contagem(web) == 0


def _item(client_user_id: str | None) -> ProviderItem:
    return ProviderItem(
        id=ITEM, institution="Banco", status="ok", updated_at=None, client_user_id=client_user_id
    )


@pytest.mark.parametrize(
    ("item", "status"),
    [
        (_item(None), 403),
        (LookupError("x"), 404),
        (PluggyError("falha"), 502),
    ],
)
def test_recusas_nao_gravam_nem_ecoam(web: str, item: Any, status: int) -> None:
    r = _como(USER_A, ProvedorDeTeste(item)).post("/conexoes", data={"itemId": ITEM})
    assert r.status_code == status
    assert ITEM not in r.text
    assert _contagem(web) == 0
