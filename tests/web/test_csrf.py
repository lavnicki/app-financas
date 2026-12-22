"""Proteção CSRF nos métodos que mudam estado (#149, NF14, R22)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.web.csrf import csrf_middleware, is_allowed

HOST = "financas.example.com"


def _app() -> FastAPI:
    app = FastAPI()
    app.middleware("http")(csrf_middleware)
    app.post("/acao")(lambda: {"ok": True})
    app.get("/acao")(lambda: {"ok": True})
    return app


client = TestClient(_app(), base_url=f"https://{HOST}")


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Sec-Fetch-Site": "same-origin"}, 200),
        ({"Sec-Fetch-Site": "none"}, 200),
        ({"Origin": "https://atacante.example.org"}, 403),
        ({"Origin": f"https://{HOST}:8443"}, 403),  # mesma máquina, outra porta
        ({"Origin": "null"}, 403),
        ({"Origin": f"https://{HOST}"}, 200),
        ({"Origin": f"http://{HOST}"}, 200),  # esquema não conta: o TLS termina antes do app
        ({}, 200),  # cliente fora do navegador
        # `Sec-Fetch-Site` manda quando os dois vêm
        ({"Sec-Fetch-Site": "cross-site", "Origin": f"https://{HOST}"}, 403),
        ({"Sec-Fetch-Site": "same-origin", "Origin": "https://atacante.example.org"}, 200),
    ],
)
def test_post(headers: dict[str, str], status: int) -> None:
    r = client.post("/acao", headers=headers)
    assert r.status_code == status
    if status == 403:  # corpo curto, sem ecoar os headers
        assert len(r.text) < 40
        assert "atacante" not in r.text
        assert "cross" not in r.text


def test_get_cross_site_passa() -> None:
    headers = {"Sec-Fetch-Site": "cross-site", "Origin": "https://atacante.example.org"}
    assert client.get("/acao", headers=headers).status_code == 200


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_outros_metodos_que_mudam_estado(method: str) -> None:
    assert not is_allowed(method, "cross-site", None, HOST)
    assert is_allowed(method, "same-origin", None, HOST)


def test_origin_compara_com_host_e_porta() -> None:
    assert is_allowed("POST", None, "http://localhost:8000", "localhost:8000")
    assert not is_allowed("POST", None, "http://localhost:8000", "localhost:9000")
    assert not is_allowed("POST", None, f"https://{HOST}", "")
    assert not is_allowed("POST", None, "nao-e-url", HOST)


def test_vale_para_toda_rota_do_app() -> None:
    """Registrado em `create_app`: recusa antes da autenticação, em rota atual ou futura."""
    app_client = TestClient(main.create_app(), base_url=f"https://{HOST}")
    cross = {"Sec-Fetch-Site": "cross-site"}
    for path in ("/categorias", "/conexoes", "/rota-que-ainda-nao-existe"):
        r = app_client.post(path, headers=cross)
        assert r.status_code == 403
        assert r.headers["x-content-type-options"] == "nosniff"  # cabeçalhos de segurança
    assert app_client.get("/healthz", headers=cross).status_code == 200
    # mesma origem segue até a autenticação (sem IAP no teste, não é o 403 do CSRF)
    r = app_client.post("/rota-que-ainda-nao-existe", headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 404


def test_post_do_pluggy_connect_e_mesma_origem() -> None:
    """O `onSuccess` posta em `/conexoes` com `fetch` relativo: mesma origem, sem `mode` cors."""
    js = (Path(main.__file__).parent / "static" / "connect.js").read_text(encoding="utf-8")
    assert 'fetch("/conexoes"' in js
    assert "no-cors" not in js
    navegador = {"Sec-Fetch-Site": "same-origin", "Origin": f"https://{HOST}"}
    assert client.post("/acao", headers=navegador).status_code == 200
