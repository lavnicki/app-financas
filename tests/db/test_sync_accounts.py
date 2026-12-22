"""Rodada com Postgres (A-T13a2): faturas, empréstimos e ausências (R2, R14, R15, NF6)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool
from finapp.providers.base import (
    ProviderAccount,
    ProviderBill,
    ProviderItem,
    ProviderLoan,
    ProviderTransaction,
)
from finapp.providers.fake import FakeProvider
from finapp.sync.runner import run

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
D0 = dt.date(2024, 3, 1)
NOW = dt.datetime(2024, 3, 1, 12, tzinfo=dt.UTC)


class Scripted:
    """Provedor de teste com contas, faturas e empréstimos mutáveis; `fail` derruba a listagem."""

    def __init__(self) -> None:
        self.accounts: list[ProviderAccount] = []
        self.txs: list[ProviderTransaction] = []
        self.bills: dict[str, list[ProviderBill]] = {}
        self.loans: dict[str, list[ProviderLoan]] = {}
        self.fail: set[str] = set()

    def get_item(self, item_id: str) -> ProviderItem:
        return ProviderItem(id=item_id, institution="B", status="ok", updated_at=None)

    def account(self, acc: str, kind: Any, item: str = "i1") -> None:
        self.accounts.append(ProviderAccount(
            id=acc, item_id=item, kind=kind, name=acc, balance=None, credit_limit=None,
            raw={"id": acc},
        ))  # fmt: skip

    def loan(self, id: str, acc: str | None, outstanding: str = "100", item: str = "i1") -> None:
        self.loans[item] = [x for x in self.loans.get(item, []) if x.id != id] + [ProviderLoan(
            id=id, account_id=acc, outstanding=Decimal(outstanding), installment_amount=None,
            installments_paid=None, installments_total=None, end_date=None, raw={"id": id},
        )]  # fmt: skip

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        if "accounts" in self.fail:
            raise RuntimeError("provedor fora")
        return [a for a in self.accounts if a.item_id == item_id]

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        return [t for t in self.txs if t.account_id == account_id]

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        return self.bills.get(account_id, [])

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        if "loans" in self.fail:
            raise RuntimeError("provedor fora")
        return self.loans.get(item_id, [])


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    """Banco limpo, pool do job como `finapp_sync` e uma conexão de superusuário para conferir."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        yield c
        close_pool()


def _user(adm: psycopg.Connection, *items: str) -> None:
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    for item in items:
        adm.execute(
            "insert into connections (user_id, provider_item_id, institution, status)"
            " values (%s, %s, %s, 'ok')",
            (u, item, item),
        )


def _one(adm: psycopg.Connection, sql: str, *args: object) -> Any:
    row = adm.execute(sql, args or None).fetchone()
    return row[0] if row and len(row) == 1 else row


def _rodar(p: Any) -> None:
    assert run(p, D0, now=NOW).connections_error == 0


def test_fake_grava_faturas_emprestimo_e_bruto(adm: psycopg.Connection) -> None:
    _user(adm, "item-exemplo-1")
    fake, hoje = FakeProvider(FIXTURES), dt.date(2026, 10, 31)
    for _ in range(2):  # (10): o empréstimo sem conta entra uma vez só em duas rodadas
        adm.execute("update connections set provider_updated_at = null")  # força reimportar
        assert run(fake, hoje, now=NOW).connections_ok == 1
        faturas = adm.execute(
            "select b.provider_bill_id, b.due_date, b.total_amount from bills b order by b.due_date"
        ).fetchall()
        assert faturas == [
            ("bill-exemplo-2026-10", dt.date(2026, 10, 10), Decimal("422.15")),
            ("bill-exemplo-2026-11", dt.date(2026, 11, 10), Decimal("559.80")),
        ]
        sql = "select count(*) from transactions t left join bills b on b.id = t.bill_id"
        assert _one(adm, sql + " where t.bill_id is not null and b.total_amount is null") == 0
        emprestimo = "select a.provider_account_id, a.kind, l.outstanding from loans l"
        emprestimo += " join accounts a on a.id = l.account_id"
        loans = adm.execute(emprestimo).fetchall()
        assert loans == [("loan:loan-exemplo-1", "loan", Decimal("21500.75"))]
    bruto = "select payload from raw_records where entity = %s and provider_id = %s"
    assert "minimumPaymentAmount" in _one(adm, bruto, "bill", "bill-exemplo-2026-10")
    assert _one(adm, bruto, "loan", "loan-exemplo-1")["productName"] == "Financiamento Exemplo"


def test_fatura_reservada_ganha_os_dados_no_mesmo_id(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("card", "credit_card")
    p.txs.append(ProviderTransaction(
        id="t1", account_id="card", date=D0, amount=Decimal("-5"), description="x",
        category=None, status="posted", installment_no=None, installment_total=None,
        bill_id="b1", raw={"id": "t1"},
    ))  # fmt: skip
    _rodar(p)
    sql = "select id, close_date, due_date, total_amount from bills where provider_bill_id = 'b1'"
    reservada = _one(adm, sql)
    assert reservada[1:] == (None, None, None)
    p.bills["card"] = [ProviderBill(
        id="b1", account_id="card", close_date=D0, due_date=D0 + dt.timedelta(days=10),
        total=Decimal("5"), raw={"id": "b1", "so_na_fatura": 1},
    )]  # fmt: skip
    _rodar(p)
    vencimento = D0 + dt.timedelta(days=10)
    assert _one(adm, sql) == (reservada[0], D0, vencimento, Decimal("5.00"))
    assert _one(adm, "select count(*) from bills") == 1
    assert _one(adm, "select payload from raw_records where entity = 'bill'")["so_na_fatura"] == 1


def test_emprestimo_muda_de_conta_sem_duplicar(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("fin", "loan")
    saldo = "select count(*), sum(outstanding) from loans"
    conta = "select a.provider_account_id from loans l join accounts a on a.id = l.account_id"
    for acc, esperada in (("fin", "fin"), (None, "loan:L1"), ("fin", "fin"), (None, "loan:L1")):
        p.loan("L1", acc)
        _rodar(p)
        assert _one(adm, saldo) == (1, Decimal("100.00"))
        assert _one(adm, conta) == esperada
    assert _one(adm, "select count(*) from accounts where provider_account_id = 'loan:L1'") == 1


def test_ausencias_marcadas_e_limpas(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    for acc, kind in (("chk", "checking"), ("card", "credit_card"), ("fin", "loan")):
        p.account(acc, kind)
    p.loan("L1", "fin")
    _rodar(p)
    ids = "select (select id from accounts where provider_account_id = 'card'),"
    ids += " (select id from loans where provider_loan_id = 'L1')"
    antes = _one(adm, ids)
    adm.execute("update loans set manual_overrides = '{\"outstanding\": 90}'")
    marcas = "select array_agg(provider_account_id order by 1) from accounts"
    marcas += " where missing_since is not null"
    sumido = "select missing_since is not null from loans"
    p.accounts = [a for a in p.accounts if a.id != "card"]
    p.loans.clear()
    _rodar(p)
    assert (_one(adm, marcas), _one(adm, sumido)) == (["card"], True)
    p.account("card", "credit_card")
    p.loan("L1", "fin")
    _rodar(p)
    assert (_one(adm, marcas), _one(adm, sumido)) == (None, False)
    assert _one(adm, ids) == antes
    assert _one(adm, "select manual_overrides from loans") == {"outstanding": 90}


@pytest.mark.parametrize("falha", ["accounts", "loans"])
def test_listagem_que_falha_nao_marca_ausencia(adm: psycopg.Connection, falha: str) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("chk", "checking")
    p.loan("L1", None)
    _rodar(p)
    p.fail.add(falha)
    assert run(p, D0, now=NOW).connections_error == 1
    sql = "select (select count(*) from accounts where missing_since is not null),"
    sql += " (select count(*) from loans where missing_since is not null)"
    assert _one(adm, sql) == (0, 0)


def test_emprestimo_com_conta_de_outra_conexao_e_recusado(adm: psycopg.Connection) -> None:
    _user(adm, "i1", "i2")  # #60: o provedor de i2 aponta para uma conta de i1
    p = Scripted()
    p.account("chk", "checking")
    p.loan("L1", "chk", item="i2")
    s = run(p, D0, now=NOW)
    assert (s.connections_ok, s.connections_error) == (1, 1)
    sql = "select (select count(*) from loans), (select count(*) from accounts),"
    sql += " (select count(*) from raw_records where entity = 'loan')"
    assert _one(adm, sql) == (0, 1, 0)


def test_emprestimo_de_conta_nao_importada_vai_para_a_sintetica(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("inv", "investment")
    p.loan("L1", "inv")
    assert run(p, D0, now=NOW).connections_ok == 1
    sql = "select a.provider_account_id from loans l join accounts a on a.id = l.account_id"
    assert adm.execute(sql).fetchall() == [("loan:L1",)]
    assert _one(adm, "select count(*) from accounts where provider_account_id = 'inv'") == 0


def test_fatura_chega_so_pela_listagem_e_sintetica_antiga_fica_ausente(
    adm: psycopg.Connection,
) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("card", "credit_card")
    p.bills["card"] = [ProviderBill(
        id="b1", account_id="card", close_date=D0, due_date=D0, total=Decimal("7"),
        raw={"id": "b1"},
    )]  # fmt: skip
    p.account("fin", "loan")
    p.loan("L1", None)
    _rodar(p)  # sem nenhuma transação: a fatura vem só da listagem
    assert _one(adm, "select total_amount from bills where provider_bill_id = 'b1'") == 7
    p.loan("L1", "fin")  # passa da conta sintética para a real
    _rodar(p)
    sql = "select missing_since is not null from accounts where provider_account_id = 'loan:L1'"
    assert _one(adm, sql) is True
