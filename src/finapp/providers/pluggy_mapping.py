"""Conversão do JSON da Pluggy para os modelos neutros (ADR-03). Funções puras, sem I/O.

Usada por `PluggyProvider` e `FakeProvider`. `raw` leva o objeto como foi recebido.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Literal

from finapp.providers.base import (
    ProviderAccount,
    ProviderBill,
    ProviderItem,
    ProviderLoan,
    ProviderTransaction,
)

Json = dict[str, Any]

_BRASILIA = dt.timezone(dt.timedelta(hours=-3))
_STATUS_ITEM: Mapping[str, Literal["ok", "login_error", "outdated"]] = {
    "UPDATED": "ok",
    "UPDATING": "ok",
    "LOGIN_ERROR": "login_error",
    "WAITING_USER_INPUT": "login_error",
    "OUTDATED": "outdated",
}
_TIPO_CONTA: Mapping[str, Literal["checking", "credit_card"]] = {
    "BANK": "checking",
    "CREDIT": "credit_card",
}
_STATUS_TX: Mapping[str, Literal["pending", "posted"]] = {"PENDING": "pending", "POSTED": "posted"}
_SINAL: Mapping[str, int] = {"DEBIT": -1, "CREDIT": 1}


def _dinheiro(valor: float | str | None) -> Decimal | None:
    # Via `str`: o float do JSON vira `Decimal` sem os resíduos binários.
    return None if valor is None else Decimal(str(valor))


def _data(valor: str) -> dt.date:
    """Data no fuso do Brasil. Meia-noite UTC exata é data sem hora e não muda de dia."""
    instante = dt.datetime.fromisoformat(valor)
    if instante.time() == dt.time(0):
        return instante.date()
    return instante.astimezone(_BRASILIA).date()


def to_item(raw: Json) -> ProviderItem:
    atualizado = raw.get("lastUpdatedAt")
    dono = raw.get("clientUserId")
    return ProviderItem(
        id=raw["id"],
        institution=raw["connector"]["name"],
        status=_STATUS_ITEM.get(raw["status"], "error"),
        updated_at=dt.datetime.fromisoformat(atualizado) if atualizado else None,
        client_user_id=dono if isinstance(dono, str) else None,
    )


def to_account(raw: Json) -> ProviderAccount:
    return ProviderAccount(
        id=raw["id"],
        item_id=raw["itemId"],
        kind=_TIPO_CONTA.get(raw["type"], "other"),
        name=raw["name"],
        balance=_dinheiro(raw.get("balance")),
        credit_limit=_dinheiro((raw.get("creditData") or {}).get("creditLimit")),
        raw=raw,
    )


def to_transaction(raw: Json) -> ProviderTransaction:
    # O sinal vem de `type`: no cartão a Pluggy manda compra positiva. Tipo desconhecido falha.
    valor = raw.get("amountInAccountCurrency")
    if valor is None:
        valor = raw["amount"]
    cartao = raw.get("creditCardMetadata") or {}
    return ProviderTransaction(
        id=raw["id"],
        account_id=raw["accountId"],
        date=_data(raw["date"]),
        amount=abs(Decimal(str(valor))) * _SINAL[raw["type"]],
        description=raw["description"],
        category=raw.get("category"),
        status=_STATUS_TX[raw["status"]],
        installment_no=cartao.get("installmentNumber"),
        installment_total=cartao.get("totalInstallments"),
        bill_id=cartao.get("billId"),
        raw=raw,
    )


def to_bill(raw: Json, account_id: str) -> ProviderBill:
    """Pluggy's bill does not carry the account (it comes from the query); the closing date is
    optional."""
    fechamento = raw.get("billClosingDate")
    return ProviderBill(
        id=raw["id"],
        account_id=account_id,
        close_date=_data(fechamento) if fechamento else None,
        due_date=_data(raw["dueDate"]),
        total=Decimal(str(raw["totalAmount"])),
        raw=raw,
    )


def to_loan(raw: Json) -> ProviderLoan:
    """A Pluggy não documenta a conta do empréstimo nem o valor da parcela."""
    parcelas = raw.get("installments") or {}
    fim = raw.get("dueDate")
    return ProviderLoan(
        id=raw["id"],
        account_id=None,
        outstanding=_dinheiro((raw.get("payments") or {}).get("contractOutstandingBalance")),
        installment_amount=None,
        installments_paid=parcelas.get("paidInstallments"),
        installments_total=parcelas.get("totalNumberOfInstallments"),
        end_date=_data(fim) if fim else None,
        raw=raw,
    )
