"""Modelos neutros do provedor de dados (A-T5; NF1, ADR-03)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from finapp.providers.base import (
    ProviderAccount,
    ProviderBill,
    ProviderItem,
    ProviderLoan,
    ProviderTransaction,
)

RAW: dict[str, Any] = {"id": "x", "amount": 10.5, "extra": {"a": None}}

EXEMPLOS: dict[type[BaseModel], dict[str, Any]] = {
    ProviderItem: {"id": "i1", "institution": "Banco Exemplo", "status": "ok", "updated_at": None},
    ProviderAccount: {
        "id": "a1",
        "item_id": "i1",
        "kind": "checking",
        "name": "Conta",
        "balance": Decimal("10.00"),
        "credit_limit": None,
        "raw": RAW,
    },
    ProviderTransaction: {
        "id": "t1",
        "account_id": "a1",
        "date": dt.date(2026, 1, 2),
        "amount": Decimal("-10.50"),
        "description": "Compra",
        "category": None,
        "status": "posted",
        "installment_no": None,
        "installment_total": None,
        "bill_id": None,
        "raw": RAW,
    },
    ProviderBill: {
        "id": "b1",
        "account_id": "a1",
        "close_date": None,
        "due_date": dt.date(2026, 2, 10),
        "total": Decimal("100.00"),
        "raw": RAW,
    },
    ProviderLoan: {
        "id": "l1",
        "account_id": None,
        "outstanding": Decimal("5000.00"),
        "installment_amount": Decimal("250.00"),
        "installments_paid": 2,
        "installments_total": 24,
        "end_date": None,
        "raw": RAW,
    },
}

DINHEIRO = [
    (ProviderAccount, "balance"),
    (ProviderAccount, "credit_limit"),
    (ProviderTransaction, "amount"),
    (ProviderBill, "total"),
    (ProviderLoan, "outstanding"),
    (ProviderLoan, "installment_amount"),
]


@pytest.mark.parametrize("modelo", EXEMPLOS)
def test_modelo_valida_e_e_imutavel(modelo: type[BaseModel]) -> None:
    obj = modelo(**EXEMPLOS[modelo])
    with pytest.raises(ValidationError):
        obj.id = "outro"  # type: ignore[attr-defined]


@pytest.mark.parametrize(("modelo", "campo"), DINHEIRO)
@pytest.mark.parametrize("valor", [10.5, 10, True])
def test_dinheiro_rejeita_tipo_que_nao_e_decimal_nem_str(
    modelo: type[BaseModel], campo: str, valor: object
) -> None:
    with pytest.raises(ValidationError, match=campo):
        modelo(**{**EXEMPLOS[modelo], campo: valor})


@pytest.mark.parametrize(("modelo", "campo"), DINHEIRO)
def test_dinheiro_aceita_str(modelo: type[BaseModel], campo: str) -> None:
    obj = modelo(**{**EXEMPLOS[modelo], campo: "-1234.56"})
    assert getattr(obj, campo) == Decimal("-1234.56")


@pytest.mark.parametrize("valor", ["abc", "NaN", "Infinity"])
def test_dinheiro_rejeita_str_que_nao_e_numero_finito(valor: str) -> None:
    with pytest.raises(ValidationError):
        ProviderBill(**{**EXEMPLOS[ProviderBill], "total": valor})


def test_saldo_nulo_e_preservado() -> None:
    conta = ProviderAccount(**{**EXEMPLOS[ProviderAccount], "balance": None})
    assert conta.balance is None


@pytest.mark.parametrize(
    ("modelo", "campo"),
    [(ProviderTransaction, "amount"), (ProviderBill, "total")],
)
def test_dinheiro_obrigatorio_rejeita_nulo(modelo: type[BaseModel], campo: str) -> None:
    with pytest.raises(ValidationError):
        modelo(**{**EXEMPLOS[modelo], campo: None})


@pytest.mark.parametrize(
    ("modelo", "campo"),
    [(ProviderItem, "status"), (ProviderAccount, "kind"), (ProviderTransaction, "status")],
)
def test_valor_fora_do_literal_e_rejeitado(modelo: type[BaseModel], campo: str) -> None:
    with pytest.raises(ValidationError):
        modelo(**{**EXEMPLOS[modelo], campo: "desconhecido"})


@pytest.mark.parametrize(
    "modelo", [ProviderAccount, ProviderTransaction, ProviderBill, ProviderLoan]
)
def test_raw_guarda_o_json_como_veio(modelo: type[BaseModel]) -> None:
    obj = modelo(**EXEMPLOS[modelo])
    assert obj.raw == RAW  # type: ignore[attr-defined]


def test_erro_de_validacao_nao_expoe_o_valor_recebido() -> None:
    """Regra 4: se o erro for para o log, não leva dado pessoal nem financeiro."""
    with pytest.raises(ValidationError) as erro:
        ProviderBill(**{**EXEMPLOS[ProviderBill], "total": 98765.43})
    assert "98765" not in str(erro.value)
