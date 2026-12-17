"""Contrato do `PluggyProvider` com a Pluggy simulada por `respx` (A-T7; R1, R2, R4, NF1, NF3)."""

from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from finapp.providers.pluggy import PluggyError, PluggyProvider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
BASE = "https://api.pluggy.ai"
ITEM = "item-exemplo-1"
CORRENTE = "acc-exemplo-corrente"
CARTAO = "acc-exemplo-cartao"
INICIO = dt.date(2026, 9, 1)


def _json(nome: str) -> Any:
    return json.loads((FIXTURES / nome).read_text(encoding="utf-8"))


class Relogio:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def pluggy() -> respx.MockRouter:
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        router.post("/auth", name="auth").respond(json={"apiKey": "chave-1"})
        yield router


@pytest.fixture
def esperas() -> list[float]:
    return []


@pytest.fixture
def provider(pluggy: respx.MockRouter, esperas: list[float]) -> PluggyProvider:
    return PluggyProvider("cid", "csecret", sleep=esperas.append, clock=Relogio())


def test_item_contas_faturas_emprestimos(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    pluggy.get(f"/items/{ITEM}").respond(json=_json("item.json"))
    contas = pluggy.get("/accounts", params={"itemId": ITEM}).respond(json=_json("accounts.json"))
    faturas = pluggy.get("/bills", params={"accountId": CARTAO}).respond(json=_json("bills.json"))
    emprest = pluggy.get("/loans", params={"itemId": ITEM}).respond(json=_json("loans.json"))

    assert provider.get_item(ITEM).institution == "Banco Exemplo"
    assert {c.id for c in provider.list_accounts(ITEM)} == {
        "acc-exemplo-corrente",
        "acc-exemplo-poupanca",
        CARTAO,
    }
    assert [b.account_id for b in provider.list_bills(CARTAO)] == [CARTAO, CARTAO]
    assert [ln.id for ln in provider.list_loans(ITEM)] == ["loan-exemplo-1"]
    assert contas.called
    assert faturas.called
    assert emprest.called
    assert pluggy.calls.last.request.headers["X-API-KEY"] == "chave-1"


def test_paginacao_por_cursor_junta_as_duas_paginas(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    resultados = _json("transactions_checking.json")["results"]
    meio = len(resultados) // 2
    ids = [r["id"] for r in resultados]
    proxima = f"?accountId={CORRENTE}&dateFrom=2026-09-01&after=CURSOR2"

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("after") == "CURSOR2":
            return httpx.Response(200, json={"results": resultados[meio:], "next": None})
        return httpx.Response(200, json={"results": resultados[:meio], "next": proxima})

    rota = pluggy.get("/v2/transactions").mock(side_effect=responder)

    txs = provider.list_transactions(CORRENTE, INICIO)

    # Ids das duas páginas, na ordem, sem duplicar.
    assert [t.id for t in txs] == ids
    assert len(set(ids)) == len(ids)
    assert 0 < meio < len(ids)
    primeira, segunda = (c.request.url for c in rota.calls)
    assert primeira.params["accountId"] == CORRENTE
    assert primeira.params["dateFrom"] == "2026-09-01"
    assert "after" not in primeira.params
    assert "page" not in primeira.params
    assert segunda.params["after"] == "CURSOR2"
    assert segunda.params["accountId"] == CORRENTE
    assert segunda.host == "api.pluggy.ai"
    assert rota.call_count == 2


def test_rota_antiga_nunca_e_usada(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    antiga = pluggy.get("/transactions").respond(500)
    pluggy.get("/v2/transactions").respond(json={"results": [], "next": None})
    assert provider.list_transactions(CORRENTE, INICIO) == []
    assert not antiga.called


def test_api_key_reutilizada_ate_expirar(pluggy: respx.MockRouter, esperas: list[float]) -> None:
    relogio = Relogio()
    provider = PluggyProvider("cid", "csecret", sleep=esperas.append, clock=relogio)
    pluggy.get("/accounts").respond(json=_json("accounts.json"))
    auth = pluggy.routes["auth"]

    provider.list_accounts(ITEM)
    provider.list_accounts(ITEM)
    assert auth.call_count == 1
    assert json.loads(auth.calls[0].request.content) == {
        "clientId": "cid",
        "clientSecret": "csecret",
    }

    relogio.t += 3 * 3600
    provider.list_accounts(ITEM)
    assert auth.call_count == 2


def test_429_respeita_retry_after(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    pluggy.get(f"/items/{ITEM}").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(200, json=_json("item.json")),
        ]
    )
    assert provider.get_item(ITEM).id == ITEM
    assert esperas == [2.0, 3.0]


def test_429_desiste_apos_3_tentativas_sem_vazar_dados(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    rota = pluggy.get(f"/items/{ITEM}").respond(429, headers={"Retry-After": "1"})
    with pytest.raises(PluggyError) as erro:
        provider.get_item(ITEM)
    assert rota.call_count == 3
    assert ITEM not in str(erro.value)
    assert "429" in str(erro.value)


def test_erro_http_sem_ids(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    pluggy.get("/accounts").respond(500, json={"message": "falha em acc-exemplo-corrente 5000"})
    with pytest.raises(PluggyError) as erro:
        provider.list_accounts(ITEM)
    texto = str(erro.value)
    assert ITEM not in texto
    assert "acc-exemplo" not in texto
    assert "5000" not in texto


def test_connect_token_e_delete(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    token = pluggy.post("/connect_token").respond(json={"accessToken": "tok-1"})
    apagar = pluggy.delete(f"/items/{ITEM}").respond(200, json={})
    assert provider.create_connect_token("user-1") == "tok-1"
    assert json.loads(token.calls[0].request.content) == {"clientUserId": "user-1"}
    provider.delete_item(ITEM)
    assert apagar.called


def test_saldo_nulo_vira_none(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    dados = _json("accounts.json")
    dados["results"][0]["balance"] = None
    pluggy.get("/accounts").respond(json=dados)
    contas = provider.list_accounts(ITEM)
    assert contas[0].balance is None
    assert contas[1].balance == Decimal("300.0")


def test_retry_after_longo_encerra_sem_repetir(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    rota = pluggy.get(f"/items/{ITEM}").respond(429, headers={"Retry-After": "120"})
    with pytest.raises(PluggyError):
        provider.get_item(ITEM)
    assert rota.call_count == 1
    assert esperas == []


def test_retry_after_em_data_http(pluggy: respx.MockRouter, esperas: list[float]) -> None:
    agora = dt.datetime(2026, 11, 1, 12, 0, 0, tzinfo=dt.UTC)
    provider = PluggyProvider("cid", "csecret", sleep=esperas.append, agora=lambda: agora)
    pluggy.get(f"/items/{ITEM}").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "Sun, 01 Nov 2026 12:00:07 GMT"}),
            httpx.Response(200, json=_json("item.json")),
        ]
    )
    assert provider.get_item(ITEM).id == ITEM
    assert esperas == [7.0]


def test_retry_after_em_data_distante_encerra(
    pluggy: respx.MockRouter, esperas: list[float]
) -> None:
    agora = dt.datetime(2026, 11, 1, 12, 0, 0, tzinfo=dt.UTC)
    provider = PluggyProvider("cid", "csecret", sleep=esperas.append, agora=lambda: agora)
    pluggy.get(f"/items/{ITEM}").respond(
        429, headers={"Retry-After": "Sun, 01 Nov 2026 13:00:00 GMT"}
    )
    with pytest.raises(PluggyError):
        provider.get_item(ITEM)
    assert esperas == []


def test_campo_invalido_em_200_vira_erro_fixo(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    dados = _json("transactions_checking.json")
    dados["results"][0]["date"] = "VALOR-SECRETO-123"
    dados["next"] = None
    pluggy.get("/v2/transactions").respond(json=dados)
    with pytest.raises(PluggyError) as erro:
        provider.list_transactions(CORRENTE, INICIO)
    assert "VALOR-SECRETO-123" not in str(erro.value)
    assert erro.value.__cause__ is None
    assert erro.value.__context__ is None
    assert erro.value.__suppress_context__ is False


def test_corpo_sem_results_vira_erro_fixo(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    pluggy.get("/accounts").respond(json={"outro": 1})
    with pytest.raises(PluggyError):
        provider.list_accounts(ITEM)


def test_url_nao_aparece_nos_logs_info(
    pluggy: respx.MockRouter, provider: PluggyProvider, caplog: pytest.LogCaptureFixture
) -> None:
    pluggy.get("/v2/transactions").respond(json={"results": [], "next": None})
    with caplog.at_level(logging.INFO):
        provider.list_transactions("acc-fictica-999", INICIO)
    assert "acc-fictica-999" not in caplog.text
