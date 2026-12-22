"""A-T3c: contas, faturas e empréstimos, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal

import psycopg
import pytest

from finapp.db.repos import accounts, connections

A = uuid.UUID("00000000-0000-4000-8000-0000000000a3")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b3")
T0 = datetime(2026, 12, 1, 12, tzinfo=UTC)

AsApp = Callable[[uuid.UUID | None], None]


@pytest.fixture
def conta_de_a(conn: psycopg.Connection, as_app: AsApp) -> accounts.Account:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )
    as_app(A)
    c = connections.upsert_connection(conn, "item-a", "Banco Exemplo", "UPDATED")
    connections.mark_success(conn, c.id, T0, None)
    return accounts.upsert_account(
        conn, c.id, "acc-1", "credit_card", "Cartão", Decimal("-100.00"), Decimal("5000"), T0
    )


def test_upsert_de_conta_nao_duplica(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> None:
    de_novo = accounts.upsert_account(
        conn,
        conta_de_a.connection_id,
        "acc-1",
        "credit_card",
        "Cartão 2",
        Decimal("-150.50"),
        Decimal("5000"),
        T0,
    )
    assert de_novo.id == conta_de_a.id
    assert (de_novo.user_id, de_novo.name, de_novo.balance) == (A, "Cartão 2", Decimal("-150.50"))
    vistas = accounts.list_accounts(conn)
    assert [(v.id, v.institution, v.last_success_at, v.history_from) for v in vistas] == [
        (conta_de_a.id, "Banco Exemplo", T0, None)  # sem transações: sem "dados desde"
    ]
    for dia in ("2026-10-05", "2026-09-30"):
        conn.execute(
            "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status)"
            " values (%s, %s, %s, %s, -1, 'posted')",
            (A, conta_de_a.id, dia, dia),
        )
    assert accounts.list_accounts(conn)[0].history_from == date(2026, 9, 30)
    connections.mark_error(conn, conta_de_a.connection_id, "falha", T0)
    assert accounts.list_accounts(conn)[0].error_since == T0


def test_proxima_fatura_e_upsert(conn: psycopg.Connection, conta_de_a: accounts.Account) -> None:
    acc = conta_de_a.id
    paga = accounts.upsert_bill(conn, acc, "b-nov", date(2026, 11, 3), date(2026, 11, 10), None)
    accounts.upsert_bill(conn, acc, "b-dez", date(2026, 12, 3), date(2026, 12, 10), Decimal("1"))
    dez = accounts.upsert_bill(
        conn, acc, "b-dez", date(2026, 12, 3), date(2026, 12, 10), Decimal("2")
    )
    assert [b.id for b in accounts.list_bills(conn, acc)] == [paga.id, dez.id]
    jan = accounts.upsert_bill(conn, acc, "b-jan", date(2027, 1, 3), date(2027, 1, 10), None)
    proxima = accounts.next_bill(conn, acc, date(2026, 12, 1))  # duas futuras: a mais próxima
    assert proxima is not None
    assert (proxima.id, proxima.total_amount) == (dez.id, Decimal("2"))
    assert accounts.next_bill(conn, acc, date(2026, 12, 10)) == dez  # o próprio vencimento
    assert accounts.next_bill(conn, acc, date(2026, 12, 11)) == jan
    assert accounts.next_bill(conn, acc, date(2027, 1, 11)) is None


def test_ensure_bill_reserva_e_nao_apaga(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> None:
    acc = conta_de_a.id
    reservada = accounts.ensure_bill(conn, acc, "b-1")
    completa = accounts.upsert_bill(conn, acc, "b-1", date(2026, 12, 3), date(2026, 12, 10), None)
    assert completa.id == reservada
    assert accounts.ensure_bill(conn, acc, "b-1") == reservada  # não apaga as datas
    assert accounts.list_bills(conn, acc) == [completa]


def test_emprestimo_preserva_edicao_manual(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> None:
    acc, cx = conta_de_a.id, conta_de_a.connection_id
    loan = accounts.upsert_loan(conn, cx, acc, "l-1", Decimal("900"), Decimal("100"), 1, 10, None)
    conn.execute(
        'update loans set manual_overrides = \'{"end_date": "2030-01-01"}\' where id = %s',
        (loan.id,),
    )
    de_novo = accounts.upsert_loan(
        conn, cx, acc, "l-1", Decimal("800"), Decimal("100"), 2, 10, None
    )
    assert de_novo.id == loan.id
    assert de_novo.outstanding == Decimal("800")
    assert de_novo.manual_overrides == {"end_date": "2030-01-01"}
    assert [x.id for x in accounts.list_loans(conn)] == [loan.id]


def test_emprestimo_muda_de_conta_sem_duplicar(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> None:
    cx = conta_de_a.connection_id
    sintetica = accounts.upsert_account(conn, cx, "loan:l-1", "loan", None, None, None, None)
    real = accounts.upsert_loan(conn, cx, conta_de_a.id, "l-1", Decimal("900"), *[None] * 4)
    # Conta informada → nula (vai para a sintética) → informada de novo: sempre a mesma linha.
    for conta, saldo in ((sintetica.id, "800"), (conta_de_a.id, "700")):
        movido = accounts.upsert_loan(conn, cx, conta, "l-1", Decimal(saldo), *[None] * 4)
        assert (movido.id, movido.account_id) == (real.id, conta)
    assert [(x.id, x.outstanding) for x in accounts.list_loans(conn)] == [(real.id, Decimal("700"))]


def test_outro_usuario_nao_ve_nem_grava(
    conn: psycopg.Connection, as_app: AsApp, conta_de_a: accounts.Account
) -> None:
    accounts.upsert_bill(conn, conta_de_a.id, "b-1", None, date(2026, 12, 10), None)
    accounts.upsert_loan(
        conn, conta_de_a.connection_id, conta_de_a.id, "l-1", None, None, None, None, None
    )
    as_app(B)
    assert accounts.list_accounts(conn) == []
    assert accounts.list_bills(conn, conta_de_a.id) == []
    assert accounts.next_bill(conn, conta_de_a.id, date(2026, 12, 1)) is None
    assert accounts.list_loans(conn) == []
    conn.execute("savepoint s")
    # Mesmo com a chave da conta de A, B não sobrescreve nada: a linha existe, mas o RLS barra.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        accounts.upsert_account(
            conn, conta_de_a.connection_id, "acc-1", "checking", "x", None, None, None
        )
    conn.execute("rollback to savepoint s")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        accounts.upsert_bill(conn, conta_de_a.id, "b-2", None, None, None)


def test_conta_ausente_e_marcada_e_volta(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> None:
    cx = conta_de_a.connection_id
    outra = accounts.upsert_account(conn, cx, "acc-2", "checking", "CC", None, None, None)
    assert accounts.mark_missing_accounts(conn, cx, {"acc-2"}) == 1  # só a ausente da conexão
    conn.execute("update accounts set missing_since = %s where id = %s", (T0, conta_de_a.id))
    assert accounts.mark_missing_accounts(conn, cx, {"acc-2"}) == 0  # mantém a 1ª ausência
    vistas = {v.id: v.missing_since for v in accounts.list_accounts(conn)}
    assert vistas == {conta_de_a.id: T0, outra.id: None}
    volta = accounts.upsert_account(conn, cx, "acc-1", "credit_card", "C", None, None, None)
    assert (volta.id, volta.missing_since) == (conta_de_a.id, None)


def test_emprestimo_ausente_e_marcado_e_volta(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> None:
    acc, cx = conta_de_a.id, conta_de_a.connection_id
    loan = accounts.upsert_loan(conn, cx, acc, "l-1", *[None] * 5)
    conn.execute("update loans set manual_overrides = '{\"x\": 1}' where id = %s", (loan.id,))
    assert accounts.mark_missing_loans(conn, cx, set()) == 1
    assert accounts.list_loans(conn)[0].missing_since is not None
    volta = accounts.upsert_loan(conn, cx, acc, "l-1", *[None] * 5)
    assert (volta.id, volta.missing_since, volta.manual_overrides) == (loan.id, None, {"x": 1})


@pytest.fixture
def outra_conexao_de_a(
    conn: psycopg.Connection, conta_de_a: accounts.Account
) -> tuple[uuid.UUID, accounts.Account]:
    c2 = connections.upsert_connection(conn, "item-a2", "Banco Dois", "UPDATED")
    conta2 = accounts.upsert_account(conn, c2.id, "acc-9", "loan", "Fin", None, None, None)
    return c2.id, conta2


def test_emprestimo_recusa_conta_de_outra_conexao(
    conn: psycopg.Connection,
    conta_de_a: accounts.Account,
    outra_conexao_de_a: tuple[uuid.UUID, accounts.Account],
) -> None:
    """#60: o par conexão C1 + conta de C2 é recusado sem mexer na linha (R14)."""
    cx, (_c2, conta2) = conta_de_a.connection_id, outra_conexao_de_a
    loan = accounts.upsert_loan(conn, cx, conta_de_a.id, "l-1", Decimal("900"), *[None] * 4)
    with pytest.raises(ValueError, match="não é da conexão"):
        accounts.upsert_loan(conn, cx, conta2.id, "l-1", Decimal("1"), *[None] * 4)
    with pytest.raises(ValueError, match="não é da conexão"):
        accounts.upsert_loan(conn, cx, conta2.id, "l-novo", Decimal("1"), *[None] * 4)
    assert [(x.id, x.account_id, x.outstanding) for x in accounts.list_loans(conn)] == [
        (loan.id, conta_de_a.id, Decimal("900"))  # as recusas não gravaram nada
    ]
    de_novo = accounts.upsert_loan(conn, cx, conta_de_a.id, "l-1", Decimal("800"), *[None] * 4)
    assert de_novo.id == loan.id
    assert [(x.id, x.account_id, x.outstanding) for x in accounts.list_loans(conn)] == [
        (loan.id, conta_de_a.id, Decimal("800"))
    ]


def test_ausencias_nao_atingem_outra_conexao(
    conn: psycopg.Connection,
    conta_de_a: accounts.Account,
    outra_conexao_de_a: tuple[uuid.UUID, accounts.Account],
) -> None:
    cx, (c2, conta2) = conta_de_a.connection_id, outra_conexao_de_a
    loan2 = accounts.upsert_loan(conn, c2, conta2.id, "l-9", *[None] * 5)
    accounts.upsert_loan(conn, cx, conta_de_a.id, "l-1", *[None] * 5)
    assert accounts.mark_missing_accounts(conn, cx, set()) == 1
    assert accounts.mark_missing_loans(conn, cx, set()) == 1
    contas = {v.id: v.missing_since for v in accounts.list_accounts(conn)}
    assert contas[conta2.id] is None
    assert contas[conta_de_a.id] is not None
    loans = {x.id: x.missing_since for x in accounts.list_loans(conn)}
    assert loans[loan2.id] is None
    assert len(loans) == 2
