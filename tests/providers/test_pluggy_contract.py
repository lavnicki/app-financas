"""Contrato do `PluggyProvider`: cliente HTTP e transações, com `respx` (A-T7b; NF1, NF3)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import traceback
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from finapp.providers.pluggy import PluggyError, PluggyProvider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
BASE = "https://api.pluggy.ai"
CORRENTE = "acc-exemplo-corrente"
INICIO = dt.date(2026, 9, 1)
AGORA = dt.datetime(2026, 11, 1, 12, 0, 0, tzinfo=dt.UTC)
TX = "/v2/transactions"


def _resultados() -> list[dict[str, Any]]:
    texto = (FIXTURES / "transactions_checking.json").read_text(encoding="utf-8")
    return list(json.loads(texto)["results"])


def _pag(next_: object, resultados: list[dict[str, Any]] | None = None) -> httpx.Response:
    return httpx.Response(200, json={"results": resultados or [], "next": next_})


def _cursor(after: str, conta: str = CORRENTE) -> str:
    return f"?accountId={conta}&dateFrom=2026-09-01&after={after}"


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
    return PluggyProvider("cid", "csecret", sleep=esperas.append, now=lambda: AGORA)


def test_api_key_reutilizada_ate_expirar(pluggy: respx.MockRouter, esperas: list[float]) -> None:
    agora = [AGORA]
    provider = PluggyProvider("cid", "csecret", sleep=esperas.append, now=lambda: agora[0])
    rota = pluggy.get(TX).respond(json={"results": [], "next": None})
    auth = pluggy.routes["auth"]

    provider.list_transactions(CORRENTE, INICIO)
    provider.list_transactions(CORRENTE, INICIO)
    assert auth.call_count == 1
    assert json.loads(auth.calls[0].request.content)["clientId"] == "cid"
    assert rota.calls.last.request.headers["X-API-KEY"] == "chave-1"

    agora[0] += dt.timedelta(hours=3)
    provider.list_transactions(CORRENTE, INICIO)
    assert auth.call_count == 2


def test_paginacao_por_cursor_junta_as_duas_paginas(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    resultados = _resultados()
    meio = len(resultados) // 2
    ids = [r["id"] for r in resultados]
    rota = pluggy.get(TX).mock(
        side_effect=[_pag(_cursor("CURSOR2"), resultados[:meio]), _pag(None, resultados[meio:])]
    )

    txs = provider.list_transactions(CORRENTE, INICIO)

    assert [t.id for t in txs] == ids
    assert len(set(ids)) == len(ids) > meio > 0
    base = [("accountId", CORRENTE), ("dateFrom", "2026-09-01")]
    primeira, segunda = (list(c.request.url.params.multi_items()) for c in rota.calls)
    assert primeira == base
    assert segunda == [*base, ("after", "CURSOR2")]


@pytest.mark.parametrize(
    "proximo",
    [
        None,
        "",
        12,
        "https://x.test/?after=1",
        "?accountId=" + CORRENTE,
        "?accountId=" + CORRENTE + "&after=",
        _cursor("A", "outra-conta"),
        _cursor("A") + "&after=B",
        _cursor("A") + "&accountId=" + CORRENTE,
        _cursor("A") + "&dateFrom=2026-09-02",
        "?accountId=" + CORRENTE + "&after",
        "?accountId=" + CORRENTE + "#x&after=A",
        "?accountId=" + CORRENTE + "&after=A#x",
        "//host.test?accountId=" + CORRENTE + "&after=A",
        "/outro" + _cursor("A"),
    ],
)
def test_next_invalido_encerra_sem_nova_chamada(
    pluggy: respx.MockRouter, provider: PluggyProvider, proximo: object
) -> None:
    corpo: dict[str, object] = {"results": []}
    if proximo is not None:
        corpo["next"] = proximo
    rota = pluggy.get(TX).respond(json=corpo)
    with pytest.raises(PluggyError):
        provider.list_transactions(CORRENTE, INICIO)
    assert rota.call_count == 1


@pytest.mark.parametrize("results", [{}, "", None, 7])
def test_segunda_pagina_com_results_invalido_nao_devolve_parcial(
    pluggy: respx.MockRouter, provider: PluggyProvider, results: object
) -> None:
    rota = pluggy.get(TX).mock(
        side_effect=[
            _pag(_cursor("C2"), _resultados()[:1]),
            httpx.Response(200, json={"results": results, "next": None}),
        ]
    )
    with pytest.raises(PluggyError):
        provider.list_transactions(CORRENTE, INICIO)
    assert rota.call_count == 2


@pytest.mark.parametrize("status", [302, 400, 404, 500])
def test_status_fora_de_2xx_vira_erro_fixo(
    pluggy: respx.MockRouter, provider: PluggyProvider, status: int
) -> None:
    pluggy.get(TX).respond(status, json={"results": [], "next": None})
    with pytest.raises(PluggyError) as erro:
        provider.list_transactions(CORRENTE, INICIO)
    assert str(erro.value) == "Pluggy: resposta HTTP sem sucesso"


def test_cursor_repetido_encerra_com_erro(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    rota = pluggy.get(TX).mock(side_effect=[_pag(_cursor("X"))] * 3)
    with pytest.raises(PluggyError):
        provider.list_transactions(CORRENTE, INICIO)
    assert rota.call_count == 2


def test_next_malformado_nao_vaza_o_id(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    pluggy.get(TX).mock(side_effect=[_pag("http://acc-fictica-9\uff0f.x/?after=1")])
    with pytest.raises(PluggyError) as erro:
        provider.list_transactions(CORRENTE, INICIO)
    formatado = "".join(traceback.format_exception(erro.value))
    assert "acc-fictica-9" not in str(erro.value)
    assert "acc-fictica-9" not in formatado


def test_resposta_com_campo_invalido_nao_vaza_o_valor(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    registro = {**_resultados()[0], "date": "VALOR-SECRETO-9"}
    pluggy.get(TX).respond(json={"results": [registro], "next": None})
    with pytest.raises(PluggyError) as erro:
        provider.list_transactions(CORRENTE, INICIO)
    assert "SECRETO" not in "".join(traceback.format_exception(erro.value))
    assert erro.value.__cause__ is None
    assert erro.value.__context__ is None


def test_429_respeita_retry_after_de_120s(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    rota = pluggy.get(TX).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "120"}), _pag(None)]
    )
    assert provider.list_transactions(CORRENTE, INICIO) == []
    assert esperas == [120.0]
    assert rota.call_count == 2


def test_retry_after_em_data_http_espera_7s(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    data = "Sun, 01 Nov 2026 12:00:07 GMT"
    rota = pluggy.get(TX).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": data}), _pag(None)]
    )
    assert provider.list_transactions(CORRENTE, INICIO) == []
    assert esperas == [7.0]
    assert rota.call_count == 2


def test_retry_after_acima_de_300s_encerra_sem_esperar(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    rota = pluggy.get(TX).respond(429, headers={"Retry-After": "301"})
    with pytest.raises(PluggyError):
        provider.list_transactions(CORRENTE, INICIO)
    assert rota.call_count == 1
    assert esperas == []


def test_tres_429_seguidos_esgotam_sem_dormir_apos_o_ultimo(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    rota = pluggy.get(TX).respond(429, headers={"Retry-After": "2"})
    with pytest.raises(PluggyError):
        provider.list_transactions(CORRENTE, INICIO)
    assert rota.call_count == 3
    assert esperas == [2.0, 2.0]


def test_url_e_ids_nao_aparecem_nos_logs_info(
    pluggy: respx.MockRouter, provider: PluggyProvider, caplog: pytest.LogCaptureFixture
) -> None:
    pluggy.get(TX).respond(json={"results": [], "next": None})
    with caplog.at_level(logging.INFO):
        provider.list_transactions("acc-fictica-999", INICIO)
    assert "acc-fictica-999" not in caplog.text
