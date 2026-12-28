"""Contrato do `PluggyProvider`: cliente HTTP e transações, com `respx` (A-T7b; NF1, NF3)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import traceback
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from finapp.providers.pluggy import PluggyError, PluggyProvider
from finapp.providers.pluggy_mapping import to_bill

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
BASE = "https://api.pluggy.ai"
CORRENTE = "acc-exemplo-corrente"
INICIO = dt.date(2026, 9, 1)
AGORA = dt.datetime(2026, 11, 1, 12, 0, 0, tzinfo=dt.UTC)
TX = "/v2/transactions"
CONTA = "?accountId=" + CORRENTE
FORMATO = "Pluggy: resposta fora do formato esperado"
REDE = "Pluggy: falha de rede"
ESPERA_LONGA = "Pluggy: limite de requisições, espera longa demais"
ESGOTADO = "Pluggy: limite de requisições, tentativas esgotadas"
REPETIDO = "Pluggy: cursor de paginação repetido"


def _resultados() -> list[dict[str, Any]]:
    texto = (FIXTURES / "transactions_checking.json").read_text(encoding="utf-8")
    return list(json.loads(texto)["results"])


def _pag(next_: object, resultados: list[dict[str, Any]] | None = None) -> httpx.Response:
    return httpx.Response(200, json={"results": resultados or [], "next": next_})


def _falha(provider: PluggyProvider, mensagem: str) -> PluggyError:
    """Roda a busca esperando `PluggyError` com a mensagem fixa e sem encadeamento."""
    with pytest.raises(PluggyError) as info:
        provider.list_transactions(CORRENTE, INICIO)
    assert str(info.value) == mensagem
    assert info.value.__cause__ is None
    assert info.value.__context__ is None
    return info.value


def _cursor(after: str, conta: str = CORRENTE) -> str:
    return f"?accountId={conta}&dateFrom=2026-09-01&after={after}"


@pytest.fixture
def pluggy() -> Iterator[respx.MockRouter]:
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
        CONTA,
        CONTA + "&after=",
        _cursor("A", "outra-conta"),
        _cursor("A") + "&after=B",
        _cursor("A") + "&accountId=" + CORRENTE,
        _cursor("A") + "&dateFrom=2026-09-02",
        CONTA + "&after",
        CONTA + "#x&after=A",
        CONTA + "&after=A#x",
        "//host.test" + CONTA + "&after=A",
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
    _falha(provider, FORMATO)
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
    _falha(provider, FORMATO)
    assert rota.call_count == 2


@pytest.mark.parametrize("status", [302, 400, 404, 500])
def test_status_fora_de_2xx_vira_erro_fixo(
    pluggy: respx.MockRouter, provider: PluggyProvider, status: int
) -> None:
    pluggy.get(TX).respond(status, json={"results": [], "next": None})
    _falha(provider, "Pluggy: resposta HTTP sem sucesso")


def test_cursor_repetido_encerra_com_erro(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    rota = pluggy.get(TX).mock(side_effect=[_pag(_cursor("X"))] * 3)
    _falha(provider, REPETIDO)
    assert rota.call_count == 2


def test_next_malformado_nao_vaza_o_id(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    pluggy.get(TX).mock(side_effect=[_pag("http://acc-fictica-9\uff0f.x/?after=1")])
    erro = _falha(provider, FORMATO)
    assert "acc-fictica-9" not in "".join(traceback.format_exception(erro))


def test_resposta_com_campo_invalido_nao_vaza_o_valor(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    registro = {**_resultados()[0], "date": "VALOR-SECRETO-9"}
    pluggy.get(TX).respond(json={"results": [registro], "next": None})
    erro = _falha(provider, FORMATO)
    assert "SECRETO" not in "".join(traceback.format_exception(erro))


@pytest.mark.parametrize(
    ("valor", "espera"),
    [
        ("120", 120.0),
        ("Sun, 01 Nov 2026 12:00:07 GMT", 7.0),  # IMF-fixdate
        ("Sunday, 01-Nov-26 12:00:07 GMT", 7.0),  # RFC 850
        ("Sun Nov  1 12:00:07 2026", 7.0),  # asctime
    ],
)
def test_429_retry_after_em_segundos_ou_data_http(
    pluggy: respx.MockRouter,
    provider: PluggyProvider,
    esperas: list[float],
    valor: str,
    espera: float,
) -> None:
    rota = pluggy.get(TX).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": valor}), _pag(None)]
    )
    assert provider.list_transactions(CORRENTE, INICIO) == []
    assert esperas == [espera]
    assert rota.call_count == 2


def test_retry_after_acima_de_300s_encerra_sem_esperar(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    rota = pluggy.get(TX).respond(429, headers={"Retry-After": "301"})
    _falha(provider, ESPERA_LONGA)
    assert rota.call_count == 1
    assert esperas == []


def test_tres_429_seguidos_esgotam_sem_dormir_apos_o_ultimo(
    pluggy: respx.MockRouter, provider: PluggyProvider, esperas: list[float]
) -> None:
    rota = pluggy.get(TX).respond(429, headers={"Retry-After": "2"})
    _falha(provider, ESGOTADO)
    assert rota.call_count == 3
    assert esperas == [2.0, 2.0]


def test_url_e_ids_nao_aparecem_nos_logs_info(
    pluggy: respx.MockRouter, provider: PluggyProvider, caplog: pytest.LogCaptureFixture
) -> None:
    pluggy.get(TX).respond(json={"results": [], "next": None})
    with caplog.at_level(logging.INFO):
        provider.list_transactions("acc-fictica-999", INICIO)
    assert "acc-fictica-999" not in caplog.text


def test_cursor_gigante_e_formato_sem_nova_chamada(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    rota = pluggy.get(TX).mock(side_effect=[_pag(CONTA + "&after=" + "a" * 70000)])
    _falha(provider, FORMATO)
    assert rota.call_count == 1


def test_excecao_ao_enviar_vira_erro_de_rede_sem_o_id(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    pluggy.get(TX).mock(side_effect=httpx.ConnectTimeout("acc-fictica-7"))
    erro = _falha(provider, REDE)
    assert "acc-fictica-7" not in "".join(traceback.format_exception(erro))


def test_cursor_valido_so_o_prefixo_estoura_o_limite_da_url(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    proximo = CONTA + "&after="
    proximo += "a" * (65530 - len(proximo))
    httpx.URL(proximo)  # sozinho cabe no limite do httpx
    rota = pluggy.get(TX).mock(side_effect=[_pag(proximo)])
    _falha(provider, FORMATO)
    assert rota.call_count == 1


def test_connect_token_envia_client_user_id_em_options(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    rota = pluggy.post("/connect_token").respond(json={"accessToken": "tok-1"})
    assert provider.create_connect_token("usuario-1") == "tok-1"
    corpo = json.loads(rota.calls.last.request.content)
    assert corpo == {"options": {"clientUserId": "usuario-1"}}
    assert "clientUserId" not in corpo


def test_get_item_404_vira_lookup_error(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    pluggy.get("/items/item-1").respond(404, json={})
    with pytest.raises(LookupError, match="item inexistente"):
        provider.get_item("item-1")


def test_get_item_500_continua_pluggy_error(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    pluggy.get("/items/item-1").respond(500, json={})
    with pytest.raises(PluggyError):
        provider.get_item("item-1")


def test_bill_closing_date_is_optional() -> None:
    texto = (FIXTURES / "bills.json").read_text(encoding="utf-8")
    sem, com = (to_bill(b, "acc-exemplo-cartao") for b in json.loads(texto)["results"])
    assert (sem.close_date, com.close_date) == (None, dt.date(2026, 10, 31))
    nula = json.loads(texto)["results"][0] | {"billClosingDate": None}
    assert to_bill(nula, "acc-exemplo-cartao").close_date is None
