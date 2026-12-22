"""Rotas do `PluggyProvider` com `respx` e as fixtures da A-T6 (A-T7c; R1, R4, NF1, NF3)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from finapp.providers.pluggy import PluggyError, PluggyProvider
from finapp.providers.pluggy_mapping import to_account, to_bill, to_item, to_loan

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
BASE = "https://api.pluggy.ai"
ITEM = "item-exemplo-1"
CARTAO = "acc-exemplo-cartao"
FORMATO = "Pluggy: resposta fora do formato esperado"


def _json(nome: str) -> Any:
    return json.loads((FIXTURES / nome).read_text(encoding="utf-8"))


@pytest.fixture
def pluggy() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        router.post("/auth").respond(json={"apiKey": "chave-1"})
        yield router


@pytest.fixture
def provider(pluggy: respx.MockRouter) -> Iterator[PluggyProvider]:
    with PluggyProvider("cid", "csecret", sleep=lambda _: None) as p:
        yield p


def test_get_item(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    rota = pluggy.get(f"/items/{ITEM}").respond(json=_json("item.json"))
    assert provider.get_item(ITEM) == to_item(_json("item.json"))
    assert rota.calls.last.request.headers["X-API-KEY"] == "chave-1"


def test_id_com_barra_nao_muda_o_caminho(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    rota = pluggy.get(url__regex=r".*/items/.*").respond(json=_json("item.json"))
    provider.get_item("a/../b")
    assert rota.calls.last.request.url.raw_path == b"/items/a%2F..%2Fb"


@pytest.mark.parametrize("item_id", ["", ".", ".."])
def test_get_item_recusa_id_que_o_httpx_normaliza(
    pluggy: respx.MockRouter, provider: PluggyProvider, item_id: str
) -> None:
    rota = pluggy.route().respond(json=_json("item.json"))
    with pytest.raises(PluggyError, match="id de item inválido"):
        provider.get_item(item_id)
    assert rota.call_count == 0
    assert pluggy.calls.call_count == 0


@pytest.mark.parametrize("item_id", ["", ".", ".."])
def test_delete_item_recusa_id_que_o_httpx_normaliza(
    pluggy: respx.MockRouter, provider: PluggyProvider, item_id: str
) -> None:
    rota = pluggy.route().respond(204)
    with pytest.raises(PluggyError, match="id de item inválido"):
        provider.delete_item(item_id)
    assert rota.call_count == 0
    assert pluggy.calls.call_count == 0


def test_list_accounts(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    rota = pluggy.get("/accounts").respond(json=_json("accounts.json"))
    contas = provider.list_accounts(ITEM)
    assert contas == [to_account(r) for r in _json("accounts.json")["results"]]
    assert rota.calls.last.request.url.params["itemId"] == ITEM


def test_conta_com_balance_nulo_vira_none(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    registro = {**_json("accounts.json")["results"][0], "balance": None}
    pluggy.get("/accounts").respond(json={"totalPages": 1, "results": [registro]})
    (conta,) = provider.list_accounts(ITEM)
    assert conta.balance is None


def test_list_bills(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    rota = pluggy.get("/bills").respond(json=_json("bills.json"))
    faturas = provider.list_bills(CARTAO)
    assert faturas == [to_bill(r, CARTAO) for r in _json("bills.json")["results"]]
    assert faturas[0].total == Decimal("422.15")
    assert rota.calls.last.request.url.params["accountId"] == CARTAO


def test_list_loans(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    rota = pluggy.get("/loans").respond(json=_json("loans.json"))
    assert provider.list_loans(ITEM) == [to_loan(r) for r in _json("loans.json")["results"]]
    assert rota.calls.last.request.url.params["itemId"] == ITEM


@pytest.mark.parametrize("rota", ["/accounts", "/bills", "/loans"])
def test_lista_paginada_e_erro_nao_parcial(
    pluggy: respx.MockRouter, provider: PluggyProvider, rota: str
) -> None:
    arquivo = {"/accounts": "accounts.json", "/bills": "bills.json", "/loans": "loans.json"}[rota]
    pluggy.get(rota).respond(json={**_json(arquivo), "totalPages": 2})
    chamadas = {
        "/accounts": lambda: provider.list_accounts(ITEM),
        "/bills": lambda: provider.list_bills(CARTAO),
        "/loans": lambda: provider.list_loans(ITEM),
    }
    with pytest.raises(PluggyError) as info:
        chamadas[rota]()
    assert str(info.value) == FORMATO
    assert info.value.__context__ is None


def test_create_connect_token(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    rota = pluggy.post("/connect_token").respond(json={"accessToken": "tok-1"})
    assert provider.create_connect_token("usuario-1") == "tok-1"
    assert json.loads(rota.calls.last.request.content) == {"options": {"clientUserId": "usuario-1"}}


def test_connect_token_ausente_e_erro(pluggy: respx.MockRouter, provider: PluggyProvider) -> None:
    pluggy.post("/connect_token").respond(json={})
    with pytest.raises(PluggyError, match="formato"):
        provider.create_connect_token("usuario-1")


@pytest.mark.parametrize("resposta", [httpx.Response(204), httpx.Response(200, json={"id": ITEM})])
def test_delete_item(
    pluggy: respx.MockRouter, provider: PluggyProvider, resposta: httpx.Response
) -> None:
    rota = pluggy.delete(f"/items/{ITEM}").mock(return_value=resposta)
    assert provider.delete_item(ITEM) is None
    assert rota.call_count == 1


def test_rotas_usam_429_e_erros_do_cliente(
    pluggy: respx.MockRouter, provider: PluggyProvider
) -> None:
    pluggy.get(f"/items/{ITEM}").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(500)]
    )
    with pytest.raises(PluggyError, match="sem sucesso"):
        provider.get_item(ITEM)


def test_to_item_client_user_id_da_fixture_intacta() -> None:
    assert to_item(_json("item.json")).client_user_id == "00000000-0000-4000-8000-0000000000a1"


@pytest.mark.parametrize(
    ("extra", "esperado"),
    [
        ({"clientUserId": None}, None),
        ({"clientUserId": 123}, None),
        ({"__sem_chave__": True}, None),
    ],
)
def test_to_item_client_user_id(extra: dict[str, Any], esperado: str | None) -> None:
    raw = {k: v for k, v in _json("item.json").items() if k != "clientUserId"}
    raw.update({k: v for k, v in extra.items() if k != "__sem_chave__"})
    assert to_item(raw).client_user_id == esperado
