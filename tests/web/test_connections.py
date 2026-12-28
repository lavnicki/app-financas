"""Tela Conexões (A-T20b; R1, R3, R19): página, CSP, bundle fixado e token fora dos logs."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.db.repos import accounts
from finapp.db.repos import connections as repo
from finapp.web import deps
from finapp.web.routes import connections as rota

BUNDLE = main.WEB_DIR / "static" / "vendor" / "pluggy-connect-2.10.1.js"
SHA256_BUNDLE = "e2ea5b28d2fa85bd29351666963f7b849973388280599c170686647594476096"
TOKEN = "token-secreto-do-widget"
USER = uuid4()


class Provedor:
    def create_connect_token(self, client_user_id: str) -> str:
        assert client_user_id == str(USER)
        return TOKEN


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    main.app.dependency_overrides[deps.current_user] = lambda: deps.CurrentUser(id=USER)
    main.app.dependency_overrides[deps.db_session] = lambda: object()
    main.app.dependency_overrides[rota.get_provider] = lambda: Provedor()
    monkeypatch.setattr(repo, "list_connections", lambda conn: [])
    monkeypatch.setattr(accounts, "list_accounts", lambda conn: [])
    monkeypatch.setattr(accounts, "list_loans", lambda conn: [])
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def _csp(r: Any) -> str:
    return str(r.headers["content-security-policy"])


def test_bundle_e_o_oficial() -> None:
    assert hashlib.sha256(BUNDLE.read_bytes()).hexdigest() == SHA256_BUNDLE


def test_pagina_carrega_scripts_e_botao(client: TestClient) -> None:
    r = client.get("/conexoes")
    assert r.status_code == 200
    assert "/static/vendor/pluggy-connect-2.10.1.js" in r.text
    assert "/static/connect.js" in r.text
    assert 'id="conectar"' in r.text
    assert "Dados atualizados 1x por dia pelo provedor" in r.text
    js = (main.WEB_DIR / "static" / "connect.js").read_text(encoding="utf-8")
    assert 'getElementById("conectar")' in js
    assert "cspNonce" in js


def test_css_do_modal_so_em_conexoes_e_casa_com_o_bundle(client: TestClient) -> None:
    # #186: a CSP bloqueia o <style> do modal; o `connect.css` repõe as mesmas classes.
    assert '<link rel="stylesheet" href="/static/connect.css">' in client.get("/conexoes").text
    assert "connect.css" not in client.get("/inicio").text
    css = client.get("/static/connect.css")
    assert (css.status_code, css.headers["content-type"][:8]) == (200, "text/css")
    bundle = BUNDLE.read_text(encoding="utf-8")
    sufixos = set(re.findall(r'\[(?:class|id)[*$]="_([a-z-]+)"\]', css.text))
    assert sufixos >= {"modal", "modal-overlay", "container", "prerender-frame", "visible"}
    for nome in sufixos:
        assert f"}}_{nome}" in bundle or f"containerCssClassName('{nome}')" in bundle, nome
    janela, celular = re.findall(r'\[id\$="_modal"\] \{([^}]*)\}', css.text)
    assert "width: 400px" in janela
    assert "height: 600px" in janela
    assert "@media (max-width: 500px)" in css.text.split(celular)[0]
    assert "width: 100%; height: 100%" in celular


def test_csp_com_nonce_novo_e_sem_inseguros(client: TestClient) -> None:
    r1, r2 = client.get("/conexoes"), client.get("/conexoes")
    for r in (r1, r2):
        csp = _csp(r)
        assert "frame-src https://connect.pluggy.ai" in csp
        assert "connect-src 'self' https://api.pluggy.ai" in csp
        assert "unsafe-inline" not in csp
        assert "unsafe-eval" not in csp
        nonce = re.search(r"'nonce-([^']+)'", csp)
        assert nonce
        assert f'data-csp-nonce="{nonce.group(1)}"' in r.text
    assert _csp(r1) != _csp(r2)


def test_outras_paginas_mantem_a_csp(client: TestClient) -> None:
    csp = _csp(client.get("/inicio"))
    assert "pluggy" not in csp
    assert "nonce" not in csp


def test_item_id_vazio_da_400_generico(client: TestClient) -> None:
    for corpo in ("itemId=", "itemId=" + "x" * 201, ""):
        r = client.post(
            "/conexoes",
            content=corpo,
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        assert r.status_code == 400
        assert "x" * 20 not in r.text


def test_item_id_sem_content_type_urlencoded_da_415(client: TestClient) -> None:
    r = client.post("/conexoes", content="itemId=abc", headers={"content-type": "text/plain"})
    assert r.status_code == 415


def test_token_no_json_e_fora_dos_logs(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.post("/conexoes/token")
    assert r.status_code == 200
    assert r.json() == {"token": TOKEN}
    assert TOKEN not in caplog.text
    assert TOKEN not in str(r.headers)  # o token só vai no corpo JSON, nunca em cabeçalho


def test_ultima_atualizacao_no_fuso_de_sao_paulo(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = repo.Connection(
        id=uuid4(), user_id=USER, provider="fake", provider_item_id="i", institution="Banco",
        status="UPDATED", provider_updated_at=None, error_since=None, error_notified_at=None,
        last_success_at=datetime(2026, 1, 1, 2, 30, tzinfo=UTC), last_error=None,
    )  # fmt: skip
    monkeypatch.setattr(repo, "list_connections", lambda conn: [c])
    assert "31/12/2025 23:30" in client.get("/conexoes").text


def _conexao(nome: str, erro: str | None = None) -> repo.Connection:
    return repo.Connection(
        id=uuid4(), user_id=USER, provider="fake", provider_item_id="i", institution=nome,
        status="LOGIN_ERROR" if erro else "UPDATED", provider_updated_at=None, error_since=None,
        error_notified_at=None, last_success_at=None, last_error=erro,
    )  # fmt: skip


def test_mapa_marca_a_conexao_com_falha_e_a_lista_diz_em_texto(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert 'class="mapa"' not in client.get("/conexoes").text  # sem conexões não há mapa
    lista = [_conexao("Banco Azul"), _conexao("Banco <Verde>", erro="detalhe interno")]
    monkeypatch.setattr(repo, "list_connections", lambda conn: lista)
    html = client.get("/conexoes").text
    mapa = html.split('class="mapa"')[1].split("</svg>")[0]
    assert (mapa.count("<path"), mapa.count('class="falha"')) == (3, 1)
    assert html.count("Falha na última atualização") == 1
    assert "status na Pluggy: LOGIN_ERROR" in html
    assert "detalhe interno" not in html
    assert "<Verde>" not in html
    assert "<table" not in html


def test_nome_longo_e_cortado_so_no_mapa(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repo, "list_connections", lambda conn: [_conexao("W" * 15)])
    html = client.get("/conexoes").text
    mapa = html.split('class="mapa"')[1].split("</svg>")[0]
    assert "W" * 11 + "…" in mapa
    assert "W" * 12 not in mapa
    assert f"<h3>{'W' * 15}</h3>" in html
