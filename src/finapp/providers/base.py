"""Interface `DataProvider` e modelos neutros (NF1, ADR-03).

Nada aqui conhece um provedor específico nem faz I/O. Dinheiro é sempre `Decimal`.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, BeforeValidator, ConfigDict


def _exige_decimal_ou_str(valor: object) -> object:
    if not isinstance(valor, Decimal | str):
        raise ValueError("valor monetário exige Decimal ou str")
    return valor


# Em `Money | None`, o nulo não passa pelo validador.
Money = Annotated[Decimal, BeforeValidator(_exige_decimal_ou_str)]


class _Modelo(BaseModel):
    # `hide_input_in_errors`: a mensagem de erro não repete dado financeiro em log.
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class ProviderItem(_Modelo):
    id: str
    institution: str
    status: Literal["ok", "login_error", "outdated", "error"]
    updated_at: dt.datetime | None
    client_user_id: str | None = None
    """`clientUserId` do item na Pluggy; `None` se o item foi criado sem ele."""


class ProviderAccount(_Modelo):
    id: str
    item_id: str
    kind: Literal["checking", "credit_card", "loan", "investment", "other"]
    name: str
    balance: Money | None
    """`None`: o provedor não informou o saldo."""
    credit_limit: Money | None
    raw: dict[str, Any]
    """JSON do registro como veio do provedor (NF12, ADR-04)."""


class ProviderTransaction(_Modelo):
    id: str
    account_id: str
    date: dt.date
    amount: Money
    """Negativo é saída em todos os tipos de conta: o adapter normaliza o sinal."""
    description: str
    category: str | None
    status: Literal["pending", "posted"]
    installment_no: int | None
    installment_total: int | None
    bill_id: str | None
    raw: dict[str, Any]
    """JSON do registro como veio do provedor, sem normalizar o sinal."""


class ProviderBill(_Modelo):
    id: str
    account_id: str
    close_date: dt.date | None
    due_date: dt.date
    total: Money
    raw: dict[str, Any]


class ProviderLoan(_Modelo):
    id: str
    account_id: str | None
    outstanding: Money | None
    installment_amount: Money | None
    installments_paid: int | None
    installments_total: int | None
    end_date: dt.date | None
    raw: dict[str, Any]


class DataProvider(Protocol):
    def get_item(self, item_id: str) -> ProviderItem: ...

    def list_accounts(self, item_id: str) -> list[ProviderAccount]: ...

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]: ...

    def list_bills(self, account_id: str) -> list[ProviderBill]: ...

    def list_loans(self, item_id: str) -> list[ProviderLoan]: ...

    def create_connect_token(self, client_user_id: str) -> str: ...

    def delete_item(self, item_id: str) -> None: ...
