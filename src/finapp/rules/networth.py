"""Saldo líquido (R14), puro: sem I/O nem relógio (`now` entra como parâmetro).

Total = Σ saldos de conta corrente - Σ dívida atual dos cartões - Σ saldo devedor dos
empréstimos. A próxima fatura é só exibida pela tela, nunca somada (a dívida do cartão já
vem líquida de pagamentos no `balance`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

STALE_AFTER = timedelta(hours=36)
Kind = Literal["checking", "credit_card", "loan"]


class NetWorthItem(BaseModel):
    kind: Kind
    amount: Decimal | None  # o valor que entra na soma; `None` = desconhecido (total parcial)
    last_success_at: datetime | None
    error_since: datetime | None
    name: str = ""
    missing_since: datetime | None = None  # conta que deixou de ser listada: sai da soma


class NetWorth(BaseModel):
    total: Decimal
    by_kind: dict[str, Decimal]  # contribuição assinada de cada tipo
    stale: bool
    partial: bool
    missing: list[str]


def is_stale(last_success_at: datetime | None, error_since: datetime | None, now: datetime) -> bool:
    """Erro aberto, nenhum sucesso ainda ou último sucesso há mais de 36 h (36 h exatas não)."""
    if error_since is not None or last_success_at is None:
        return True
    return now - last_success_at > STALE_AFTER


def net_worth(items: list[NetWorthItem], now: datetime) -> NetWorth:
    by_kind: dict[str, Decimal] = {
        "checking": Decimal(0),
        "credit_card": Decimal(0),
        "loan": Decimal(0),
    }
    missing: list[str] = []
    stale = False
    for item in items:
        stale = stale or is_stale(item.last_success_at, item.error_since, now)
        if item.missing_since is not None:
            missing.append(f"{item.name}: não listada desde {item.missing_since:%d/%m/%Y}")
        elif item.amount is None:
            missing.append(f"{item.name}: valor não informado")
        elif item.kind == "checking":
            by_kind["checking"] += item.amount
        else:
            by_kind[item.kind] -= item.amount
    return NetWorth(
        total=sum(by_kind.values(), Decimal(0)),
        by_kind=by_kind,
        stale=stale,
        partial=bool(missing),
        missing=missing,
    )
