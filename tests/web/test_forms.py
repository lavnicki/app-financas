"""Leitura do formulário: tipo, tamanho e quantidade de campos (follow-up #148)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from finapp.web.forms import MAX_BODY, form_reader

_form = form_reader(5, exigir_tipo=True)
app = FastAPI()


@app.post("/f")
async def _rota(form: Annotated[dict[str, str], Depends(_form)]) -> dict[str, str]:
    return form


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_le_formulario_urlencoded(client: TestClient) -> None:
    r = client.post("/f", data={"a": "1", "b": "ç"})
    assert r.json() == {"a": "1", "b": "ç"}


def test_campos_demais_e_422(client: TestClient) -> None:
    assert client.post("/f", data={f"c{i}": "x" for i in range(6)}).status_code == 422


@pytest.mark.parametrize("tipo", ["application/json", "text/plain", ""])
def test_content_type_errado_e_415(client: TestClient, tipo: str) -> None:
    r = client.post("/f", content=b"a=1", headers={"content-type": tipo})
    assert r.status_code == 415


def test_aceita_charset_no_content_type(client: TestClient) -> None:
    h = {"content-type": "application/x-www-form-urlencoded; charset=utf-8"}
    assert client.post("/f", content=b"a=1", headers=h).json() == {"a": "1"}


def test_corpo_grande_e_413(client: TestClient) -> None:
    corpo = b"a=" + b"x" * MAX_BODY
    assert client.post("/f", content=corpo, headers=_URL).status_code == 413


def test_corpo_grande_sem_content_length_e_413(client: TestClient) -> None:
    def pedacos() -> Iterator[bytes]:
        yield b"a="
        yield b"x" * MAX_BODY

    assert client.post("/f", content=pedacos(), headers=_URL).status_code == 413


_URL = {"content-type": "application/x-www-form-urlencoded"}


def test_tipo_so_e_exigido_quando_pedido() -> None:
    frouxo = FastAPI()

    @frouxo.post("/f")
    async def _r(form: Annotated[dict[str, str], Depends(form_reader(5))]) -> dict[str, str]:
        return form

    r = TestClient(frouxo).post("/f", content=b"a=1")
    assert r.json() == {"a": "1"}
