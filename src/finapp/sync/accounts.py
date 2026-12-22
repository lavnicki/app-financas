"""Etapas da rodada para faturas e empréstimos (A-T13a2; R2, R14, ADR-04).

Cada gravação começa pelo bruto do provedor (NF12) e segue pelo repositório `db.repos.accounts`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from finapp.db.repos import accounts, raw
from finapp.db.repos.accounts import Bill, Loan
from finapp.providers.base import ProviderBill, ProviderLoan


def synthetic_account_id(provider_loan_id: str) -> str:
    """Id estável da conta local de um empréstimo que o provedor não liga a conta nenhuma."""
    return f"loan:{provider_loan_id}"


def sync_bill(conn: Any, connection_id: UUID, account_id: UUID, bill: ProviderBill) -> Bill:
    """Grava o bruto e a fatura; a reservada por `ensure_bill` ganha datas e total no mesmo id."""
    raw.upsert_raw(conn, connection_id, "bill", bill.id, bill.raw)
    return accounts.upsert_bill(
        conn, account_id, bill.id, bill.close_date, bill.due_date, bill.total
    )


def sync_loan(
    conn: Any,
    connection_id: UUID,
    loan: ProviderLoan,
    local_ids: dict[str, UUID],
    not_imported: frozenset[str] = frozenset(),
) -> tuple[Loan, str]:
    """Grava o bruto e o empréstimo; devolve o empréstimo e o id de provedor da conta usada.

    `local_ids` liga o id de provedor ao id local das contas importadas desta conexão nesta
    rodada. Sem conta informada, ou com uma conta desta conexão de tipo não importado
    (`not_imported`), o empréstimo vai para a conta sintética `loan:<id>`. Uma conta informada
    fora de `local_ids` e de `not_imported` (de outra conexão) levanta `ValueError` sem gravar
    nada (#60). `upsert_loan` acha a linha pela conexão, então trocar de conta move a
    mesma dívida (R14).
    """
    if loan.account_id is not None and loan.account_id not in not_imported:
        provider_account_id = loan.account_id
        account_id = local_ids.get(provider_account_id)
        if account_id is None:
            raise ValueError("a conta do empréstimo não é desta conexão")
    else:
        provider_account_id = synthetic_account_id(loan.id)
        sintetica = accounts.upsert_account(
            conn, connection_id, provider_account_id, "loan", None, None, None, None
        )
        account_id = sintetica.id
    raw.upsert_raw(conn, connection_id, "loan", loan.id, loan.raw)
    gravado = accounts.upsert_loan(
        conn,
        connection_id,
        account_id,
        loan.id,
        loan.outstanding,
        loan.installment_amount,
        loan.installments_paid,
        loan.installments_total,
        loan.end_date,
    )
    return gravado, provider_account_id
