"""`/health`, `/ready`, cabeçalhos, redirecionamento e registro automático das rotas (A-T15)."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.db import DatabaseError
from finapp.web import deps, routes
from finapp.web.deps import CurrentUser, app_settings, current_user

client = TestClient(main.app)  # sem `with`: o lifespan (pool do banco) não roda


def test_health_cabecalhos_e_raiz() -> None:
    r = client.get("/health")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})
    assert r.headers["content-security-policy"].startswith("default-src 'self'")
    assert "unsafe" not in r.headers["content-security-policy"]
    assert "img-src 'self' data:" in r.headers["content-security-policy"]  # ícones do Pico.css
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "same-origin"
    r = client.get("/", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/inicio")
    for arquivo in ("pico-2.1.1.min.css", "htmx-2.0.11.min.js"):
        r = client.get(f"/static/{arquivo}")
        assert (r.status_code, r.headers["cache-control"]) == (200, "no-cache")
        novo = client.get(f"/static/{arquivo}", headers={"If-None-Match": r.headers["etag"]})
        assert novo.status_code == 304


def _paths(rotas: list[Any]) -> Iterator[str]:
    """Paths of the routes, included routers too (FastAPI keeps each one as a nested router)."""
    for r in rotas:
        if (router := getattr(r, "original_router", None)) is not None:
            yield from _paths(router.routes)
        else:
            yield str(r.path)


def test_nenhuma_rota_termina_em_z() -> None:
    # O Cloud Run reserva caminhos terminados em `z`: `/healthz` recebia 404 do Google, sem
    # chegar ao app, e o smoke do deploy falhava.
    caminhos = list(_paths(main.app.routes))
    assert {"/health", "/ready", "/inicio", "/gastos/transacoes", "/relatorio"} <= set(caminhos)
    assert [c for c in caminhos if c.rstrip("/").endswith("z")] == []


def test_erro_nao_tratado_sai_como_500_generico_com_cabecalhos() -> None:
    app = main.create_app()

    @app.get("/explode")
    def explode() -> None:
        raise ValueError("dado sensível 123")

    r = TestClient(app).get("/explode")
    assert (r.status_code, r.text) == (500, "Erro interno")  # sem vazar a mensagem
    assert "img-src 'self' data:" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("erro", "status"),
    [(None, 200), (DatabaseError("x"), 503), (RuntimeError("pool não iniciado"), 503)],
)
def test_ready(monkeypatch: pytest.MonkeyPatch, erro: Exception | None, status: int) -> None:
    feitas: list[str] = []

    @contextmanager
    def sessao(timeout: float | None = None) -> Iterator[Any]:
        if erro:
            raise erro
        yield type("Conn", (), {"execute": lambda self, q: feitas.append(q)})()

    monkeypatch.setattr(main, "system_session", sessao)
    assert client.get("/ready").status_code == status
    assert feitas == ([] if erro else ["select 1"])


SONDA = """
from fastapi import APIRouter, Request
from finapp.web.deps import templates

router = APIRouter()


@router.get("/gastos/sonda")
def sonda(request: Request, nome: str = "<b>x</b>"):
    return templates.TemplateResponse(request, "sonda.html", {"nome": nome})
"""
SONDA_HTML = '{% extends "base.html" %}{% block content %}{{ nome }}{% endblock %}'


@pytest.fixture
def app_com_sonda(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    """Um módulo novo em `finapp.web.routes`, sem tocar em `main.py`."""
    (tmp_path / "sonda_t15.py").write_text(SONDA, encoding="utf-8")
    (tmp_path / "sonda.html").write_text(SONDA_HTML, encoding="utf-8")
    monkeypatch.setattr(routes, "__path__", [*routes.__path__, str(tmp_path)])
    loader = deps.templates.env.loader
    monkeypatch.setattr(loader, "searchpath", [*loader.searchpath, str(tmp_path)])  # type: ignore[union-attr]
    try:
        yield importlib.reload(main).app
    finally:
        monkeypatch.undo()
        sys.modules.pop("finapp.web.routes.sonda_t15", None)
        importlib.reload(main)


def test_modulo_em_routes_e_registrado_sozinho(app_com_sonda: FastAPI) -> None:
    c = TestClient(app_com_sonda)
    app_com_sonda.dependency_overrides[app_settings] = lambda: Settings(env="prod", db_url="x")
    assert c.get("/gastos/sonda").status_code == 401  # atrás de `current_user`
    app_com_sonda.dependency_overrides[current_user] = lambda: CurrentUser(id=uuid4())
    r = c.get("/gastos/sonda")
    assert r.status_code == 200
    assert "&lt;b&gt;x&lt;/b&gt;" in r.text  # autoescape ligado
    assert '<a href="/gastos" aria-current="page">' in r.text
    assert 'src="/static/htmx-2.0.11.min.js"' in r.text
    assert "https://" not in r.text  # nada de CDN


def test_ready_com_banco_fora_responde_503_rapido(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pool real sem banco atrás: o 503 sai no timeout curto, não nos 30 s do `getconn`."""
    import time

    from finapp.db import close_pool, init_pool

    monkeypatch.setattr(main, "READY_TIMEOUT", 0.5)
    init_pool("postgresql://u:p@127.0.0.1:1/x?connect_timeout=1")  # porta fechada
    try:
        t0 = time.monotonic()
        r = client.get("/ready")
        assert r.status_code == 503
        assert time.monotonic() - t0 < 5
    finally:
        close_pool()
