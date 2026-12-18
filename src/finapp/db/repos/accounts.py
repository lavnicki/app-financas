"""Contas, faturas e empréstimos (R2, R14, R15). Upsert pela chave do provedor (ADR-04)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row
from pydantic import BaseModel

AccountKind = Literal["checking", "credit_card", "loan"]


class Account(BaseModel):
    id: UUID
    user_id: UUID
    connection_id: UUID
    provider_account_id: str
    kind: AccountKind
    name: str | None
    balance: Decimal | None
    credit_limit: Decimal | None
    balance_at: datetime | None
    missing_since: datetime | None  # deixou de vir na listagem completa da conexão


class AccountView(Account):
    """Conta com os dados da conexão que a tela Início usa (A-T16)."""

    institution: str | None
    last_success_at: datetime | None
    error_since: datetime | None  # episódio de erro aberto (R5): o saldo fica desatualizado
    # R2: desde quando há dados (a transação mais antiga); nulo se não houver nenhuma.
    history_from: date | None


class Bill(BaseModel):
    id: UUID
    user_id: UUID
    account_id: UUID
    provider_bill_id: str
    close_date: date | None
    due_date: date | None
    total_amount: Decimal | None


class Loan(BaseModel):
    id: UUID
    user_id: UUID
    account_id: UUID
    provider_loan_id: str
    outstanding: Decimal | None
    installment_amount: Decimal | None
    installments_paid: int | None
    installments_total: int | None
    end_date: date | None
    manual_overrides: dict[str, Any]
    missing_since: datetime | None


def upsert_account(
    conn: Connection[Any],
    connection_id: UUID,
    provider_account_id: str,
    kind: AccountKind,
    name: str | None,
    balance: Decimal | None,
    credit_limit: Decimal | None,
    balance_at: datetime | None,
) -> Account:
    with conn.cursor(row_factory=class_row(Account)) as cur:
        row = cur.execute(
            "insert into accounts (user_id, connection_id, provider_account_id, kind, name,"
            " balance, credit_limit, balance_at)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid,"
            " %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (connection_id, provider_account_id) do update set"
            " kind = excluded.kind, name = excluded.name, balance = excluded.balance,"
            " credit_limit = excluded.credit_limit, balance_at = excluded.balance_at,"
            " missing_since = null returning *",
            (connection_id, provider_account_id, kind, name, balance, credit_limit, balance_at),
        ).fetchone()
    assert row is not None
    return row


def mark_missing_accounts(
    conn: Connection[Any], connection_id: UUID, present_provider_account_ids: set[str]
) -> int:
    """Depois de uma listagem completa: marca as contas da conexão que não vieram (A-T13).

    Mantém a data da 1ª ausência; a linha, o histórico e os dados ficam. `upsert_account` limpa.
    """
    cur = conn.execute(
        "update accounts set missing_since = now() where connection_id = %s"
        " and missing_since is null and provider_account_id <> all(%s)",
        (connection_id, list(present_provider_account_ids)),
    )
    return cur.rowcount


def mark_missing_loans(
    conn: Connection[Any], connection_id: UUID, present_provider_loan_ids: set[str]
) -> int:
    """O mesmo para os empréstimos da conexão (em qualquer conta dela); `upsert_loan` limpa."""
    cur = conn.execute(
        "update loans l set missing_since = now() from accounts a"
        " where a.id = l.account_id and a.connection_id = %s"
        " and l.missing_since is null and l.provider_loan_id <> all(%s)",
        (connection_id, list(present_provider_loan_ids)),
    )
    return cur.rowcount


def list_accounts(conn: Connection[Any]) -> list[AccountView]:
    with conn.cursor(row_factory=class_row(AccountView)) as cur:
        return cur.execute(
            "select a.*, c.institution, c.last_success_at, c.error_since,"
            " (select min(t.date) from transactions t where t.account_id = a.id) as history_from"
            " from accounts a join connections c on c.id = a.connection_id"
            " order by c.institution, a.kind, a.name, a.id"
        ).fetchall()


def upsert_bill(
    conn: Connection[Any],
    account_id: UUID,
    provider_bill_id: str,
    close_date: date | None,
    due_date: date | None,
    total_amount: Decimal | None,
) -> Bill:
    with conn.cursor(row_factory=class_row(Bill)) as cur:
        row = cur.execute(
            "insert into bills (user_id, account_id, provider_bill_id, close_date, due_date,"
            " total_amount)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s, %s, %s, %s)"
            " on conflict (account_id, provider_bill_id) do update set"
            " close_date = excluded.close_date, due_date = excluded.due_date,"
            " total_amount = excluded.total_amount"
            " returning *",
            (account_id, provider_bill_id, close_date, due_date, total_amount),
        ).fetchone()
    assert row is not None
    return row


def ensure_bill(conn: Connection[Any], account_id: UUID, provider_bill_id: str) -> UUID:
    """Reserva a fatura pela chave do provedor (datas e total nulos) e devolve o id local.

    Se já existe, não mexe em nada: `upsert_bill` completa a mesma linha depois.
    """
    conn.execute(
        "insert into bills (user_id, account_id, provider_bill_id)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s)"
        " on conflict (account_id, provider_bill_id) do nothing",
        (account_id, provider_bill_id),
    )
    row = conn.execute(
        "select id from bills where account_id = %s and provider_bill_id = %s",
        (account_id, provider_bill_id),
    ).fetchone()
    assert row is not None
    return UUID(str(row[0]))


def list_bills(conn: Connection[Any], account_id: UUID) -> list[Bill]:
    with conn.cursor(row_factory=class_row(Bill)) as cur:
        return cur.execute(
            "select * from bills where account_id = %s order by due_date, id", (account_id,)
        ).fetchall()


def next_bill(conn: Connection[Any], account_id: UUID, today: date) -> Bill | None:
    """A próxima fatura por vencimento (menor `due_date >= today`). Só para exibir: o provedor
    não distingue a fatura quitada antes do vencimento, então não afirma que está em aberto."""
    with conn.cursor(row_factory=class_row(Bill)) as cur:
        return cur.execute(
            "select * from bills where account_id = %s and due_date >= %s"
            " order by due_date, id limit 1",
            (account_id, today),
        ).fetchone()


def upsert_loan(
    conn: Connection[Any],
    connection_id: UUID,
    account_id: UUID,
    provider_loan_id: str,
    outstanding: Decimal | None,
    installment_amount: Decimal | None,
    installments_paid: int | None,
    installments_total: int | None,
    end_date: date | None,
) -> Loan:
    """Acha o empréstimo pela conexão e pelo id do provedor, em qualquer conta da conexão.

    Se existir, atualiza a mesma linha (inclusive movendo para `account_id`: o provedor pode
    deixar de informar a conta, A-T13), preservando o `id` e `manual_overrides`. Assim a
    dívida nunca aparece duas vezes (R14).

    `account_id` precisa ser uma conta de `connection_id` (visível ao usuário atual); senão,
    levanta `ValueError` sem gravar nada: com a conta de outra conexão, a próxima chamada
    pela conexão original não acharia a linha e duplicaria a dívida (#60).
    """
    campos = (outstanding, installment_amount, installments_paid, installments_total, end_date)
    da_conexao = conn.execute(
        "select 1 from accounts where id = %s and connection_id = %s", (account_id, connection_id)
    ).fetchone()
    if da_conexao is None:
        raise ValueError("a conta do empréstimo não é da conexão informada")
    with conn.cursor(row_factory=class_row(Loan)) as cur:
        row = cur.execute(
            "update loans l set account_id = %s, outstanding = %s, installment_amount = %s,"
            " installments_paid = %s, installments_total = %s, end_date = %s,"
            " missing_since = null"
            " from accounts a where a.id = l.account_id and a.connection_id = %s"
            " and l.provider_loan_id = %s returning l.*",
            (account_id, *campos, connection_id, provider_loan_id),
        ).fetchone()
        if row is None:
            row = cur.execute(
                "insert into loans (user_id, account_id, provider_loan_id, outstanding,"
                " installment_amount, installments_paid, installments_total, end_date)"
                " values (nullif(current_setting('app.user_id', true), '')::uuid,"
                " %s, %s, %s, %s, %s, %s, %s) returning *",
                (account_id, provider_loan_id, *campos),
            ).fetchone()
    assert row is not None
    return row


def list_loans(conn: Connection[Any]) -> list[Loan]:
    with conn.cursor(row_factory=class_row(Loan)) as cur:
        return cur.execute("select * from loans order by end_date, id").fetchall()
