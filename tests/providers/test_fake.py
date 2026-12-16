"""Fixtures fictícias no formato da Pluggy e `FakeProvider` (A-T6; NF18, G2)."""

from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from finapp.providers.base import DataProvider, ProviderTransaction
from finapp.providers.fake import FakeProvider
from finapp.providers.pluggy_mapping import to_account, to_item, to_loan, to_transaction

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
ITEM = "item-exemplo-1"
CORRENTE, POUPANCA, CARTAO = (f"acc-exemplo-{nome}" for nome in ("corrente", "poupanca", "cartao"))
INICIO = dt.date(2026, 9, 1)


@pytest.fixture
def provider() -> DataProvider:
    return FakeProvider(FIXTURES)


def _txs(provider: DataProvider, conta: str) -> dict[str, ProviderTransaction]:
    return {t.id.removeprefix("tx-exemplo-"): t for t in provider.list_transactions(conta, INICIO)}


def _json(nome: str) -> Any:
    return json.loads((FIXTURES / nome).read_text(encoding="utf-8"))


def test_item_e_contas(provider: DataProvider) -> None:
    item = provider.get_item(ITEM)
    assert (item.institution, item.status) == ("Banco Exemplo", "ok")
    assert item.updated_at == dt.datetime(2026, 10, 31, 9, tzinfo=dt.UTC)
    contas = {c.id: c for c in provider.list_accounts(ITEM)}
    assert [contas[i].kind for i in (CORRENTE, POUPANCA, CARTAO)] == [
        "checking",
        "checking",
        "credit_card",
    ]
    assert contas[CARTAO].credit_limit == Decimal("8000.0")
    assert contas[CORRENTE].credit_limit is None
    assert contas[CARTAO].raw == _json("accounts.json")["results"][2]
    assert provider.list_accounts("outro") == []
    with pytest.raises(LookupError):
        provider.get_item("outro")


def test_sinais_saida_e_sempre_negativa(provider: DataProvider) -> None:
    cartao, corrente = _txs(provider, CARTAO), _txs(provider, CORRENTE)
    assert cartao["k01"].amount == Decimal("-42.9")
    assert cartao["k01"].raw["amount"] == 42.9  # o raw não tem o sinal normalizado
    assert cartao["k06"].amount == Decimal("80.0")  # estorno
    assert cartao["k09"].amount == Decimal("422.15")  # pagamento recebido
    assert corrente["c01"].amount == Decimal("5000.0")
    assert corrente["c05"].amount == Decimal("-422.15")
    assert corrente["c03"].amount == -_txs(provider, POUPANCA)["s01"].amount


def test_parcelas_pagamento_de_fatura_e_conciliacao(provider: DataProvider) -> None:
    cartao = _txs(provider, CARTAO)
    assert [(cartao[i].installment_no, cartao[i].installment_total) for i in ("k03", "k10")] == [
        (3, 12),
        (4, 12),
    ]
    faturas = provider.list_bills(CARTAO)
    assert provider.list_bills(CORRENTE) == []
    assert [f.due_date for f in faturas] == [dt.date(2026, 10, 10), dt.date(2026, 11, 10)]
    for fatura in faturas:
        soma = sum(t.amount for t in cartao.values() if t.bill_id == fatura.id)
        assert -soma == fatura.total
    assert -_txs(provider, CORRENTE)["c05"].amount == faturas[0].total


def test_dois_meses_prefixos_e_ids_unicos(provider: DataProvider) -> None:
    contas = (CORRENTE, POUPANCA, CARTAO)
    # Direto das listas: o dicionário de `_txs` esconderia um id repetido na mesma conta.
    todas = [t for c in contas for t in provider.list_transactions(c, INICIO)]
    assert {t.date.month for t in todas} == {9, 10}
    assert max(Counter(t.id for t in todas).values()) == 1
    for prefixo in ("PAG*", "MP*", "PIX "):
        assert any(t.description.startswith(prefixo) for t in todas)


def test_pendente_que_vira_postada() -> None:
    fixture = _json("transactions_card.json")
    antes = to_transaction(fixture["previousResults"][0])
    depois = _txs(FakeProvider(FIXTURES), CARTAO)["k12"]
    assert (antes.id, antes.amount) == (depois.id, depois.amount)
    assert (antes.status, depois.status) == ("pending", "posted")
    assert antes.bill_id is None
    assert depois.bill_id is not None


def test_since_filtra_por_data(provider: DataProvider) -> None:
    datas = [t.date for t in provider.list_transactions(CARTAO, dt.date(2026, 10, 15))]
    assert min(datas) == dt.date(2026, 10, 15)


def test_emprestimo_token_e_exclusao(provider: DataProvider) -> None:
    (emprestimo,) = provider.list_loans(ITEM)
    assert emprestimo.outstanding == Decimal("21500.75")
    assert (emprestimo.installments_paid, emprestimo.installments_total) == (12, 36)
    assert emprestimo.end_date == dt.date(2028, 9, 20)
    assert provider.list_loans("outro") == []
    assert provider.create_connect_token("u1")
    provider.delete_item(ITEM)


@pytest.mark.parametrize(
    ("instante", "esperado"),
    [
        ("2026-10-02T00:00:00.000Z", dt.date(2026, 10, 2)),  # só data: não volta um dia
        ("2026-10-02T01:30:00.000Z", dt.date(2026, 10, 1)),  # 22h30 em Brasília
    ],
)
def test_data_no_fuso_do_brasil(instante: str, esperado: dt.date) -> None:
    raw = _json("transactions_card.json")["results"][0]
    assert to_transaction({**raw, "date": instante}).date == esperado


def test_compra_em_moeda_estrangeira_usa_o_valor_na_moeda_da_conta() -> None:
    raw = _json("transactions_card.json")["results"][0]
    assert to_transaction({**raw, "amountInAccountCurrency": 230.5}).amount == Decimal("-230.5")


@pytest.mark.parametrize(
    ("status", "esperado"),
    [
        ("UPDATING", "ok"),
        ("LOGIN_ERROR", "login_error"),
        ("WAITING_USER_INPUT", "login_error"),
        ("OUTDATED", "outdated"),
        ("NOVO_STATUS", "error"),
    ],
)
def test_status_do_item(status: str, esperado: str) -> None:
    assert to_item({**_json("item.json"), "status": status}).status == esperado


def test_campos_opcionais_nulos_e_tipos_desconhecidos() -> None:
    conta = _json("accounts.json")["results"][0]
    assert to_account({**conta, "balance": None}).balance is None
    assert to_account({**conta, "type": "OUTRO"}).kind == "other"
    emprestimo = to_loan({"id": "l", "installments": None, "payments": None})
    assert (emprestimo.outstanding, emprestimo.installments_total) == (None, None)
    transacao = _json("transactions_card.json")["results"][0]
    with pytest.raises(KeyError):
        to_transaction({**transacao, "type": "OUTRO"})
