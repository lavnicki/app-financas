"""Rodada com Postgres (A-T13a): importação, bruto, idempotência, estorno e janelas."""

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
D0, D1 = dt.date(2024, 3, 1), dt.date(2024, 3, 2)


def _now(d: dt.date) -> dt.datetime:
    return dt.datetime.combine(d, dt.time(12), dt.UTC)


class Scripted:
    """Provedor de teste com contas e lançamentos mutáveis; guarda o `since` de cada conta."""

    def __init__(self) -> None:
        self.accounts: dict[str, list[ProviderAccount]] = {}
        self.txs: dict[str, list[ProviderTransaction]] = {}
        self.since: dict[str, dt.date] = {}

    def get_item(self, item_id: str) -> ProviderItem:
        return ProviderItem(id=item_id, institution="B", status="ok", updated_at=None)

    def account(self, item: str, acc: str, kind: Any = "checking", balance: Any = "1") -> None:
        conta = ProviderAccount(
            id=acc, item_id=item, kind=kind, name=acc, credit_limit=None, raw={"id": acc},
            balance=None if balance is None else Decimal(balance),
        )  # fmt: skip
        self.accounts.setdefault(item, []).append(conta)

    def tx(self, acc: str, id: str, d: dt.date, amount: str = "-1", status: Any = "posted") -> None:
        t = ProviderTransaction(
            id=id, account_id=acc, date=d, amount=Decimal(amount), description="x",
            category=None, status=status, installment_no=None, installment_total=None,
            bill_id=None, raw={"id": id},
        )  # fmt: skip
        self.txs[acc] = [x for x in self.txs.get(acc, []) if x.id != id] + [t]

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        return self.accounts.get(item_id, [])

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        self.since[account_id] = since
        return [t for t in self.txs.get(account_id, []) if t.date >= since]

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        return []

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        return []


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    """Banco limpo, pool do job como `finapp_sync` e uma conexão de superusuário para conferir."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        yield c  # o pytest retoma o gerador mesmo se o teste falhar
        close_pool()


def _user(adm: psycopg.Connection, *items: str) -> list[uuid.UUID]:
    """Um usuário com uma conexão por item, na ordem dada (`institution` ordena)."""
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    sql = "insert into connections (user_id, provider_item_id, institution, status)"
    sql += " values (%s, %s, %s, 'ok') returning id"
    return [_one(adm, sql, u, it, str(n)) for n, it in enumerate(items)]


def _one(adm: psycopg.Connection, sql: str, *args: object) -> Any:
    row = adm.execute(sql, args or None).fetchone()
    return row[0] if row and len(row) == 1 else row


def test_fake_importa_grava_bruto_e_e_idempotente(adm: psycopg.Connection) -> None:
    _user(adm, "item-exemplo-1")
    fake, hoje = FakeProvider(FIXTURES), dt.date(2026, 10, 31)
    s1 = run(fake, hoje, now=_now(hoje))  # (1)
    assert (s1.connections_ok, s1.accounts, s1.inserted) == (1, 3, 19)
    contagem = "select (select count(*) from accounts), (select count(*) from transactions)"
    assert _one(adm, contagem) == (4, 19)
    payload, valor = _one(  # (7): campo só da fixture e sinal original
        adm,
        "select r.payload, t.amount from raw_records r join transactions t"
        " on t.provider_tx_id = r.provider_id where r.provider_id = 'tx-exemplo-k01'",
    )
    assert (payload["currencyCode"], payload["amount"], valor) == ("BRL", 42.9, Decimal("-42.90"))
    assert _one(adm, "select count(*) from bills where total_amount is null") == 0
    adm.execute("update connections set provider_updated_at = null")  # força reimportar
    s2 = run(fake, hoje, now=_now(hoje))  # (2)
    assert (s2.inserted, s2.updated, s2.removed, s2.unchanged > 0) == (0, 0, 0, True)
    assert _one(adm, contagem) == (4, 19)
    assert _one(adm, "select count(*) from sync_runs where status = 'ok'") == 2
    s3 = run(fake, hoje, now=_now(hoje))  # mesma data do item gravada pela 2ª rodada: pula
    assert (s3.connections_skipped, s3.connections_ok, s3.accounts, s3.unchanged) == (1, 0, 0, 0)
    assert _one(adm, contagem) == (4, 19)


def test_efetivacao_estorno_e_pendencia_antiga(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("i1", "chk")
    p.tx("chk", "pend", D0 - dt.timedelta(days=30), status="pending")
    p.tx("chk", "est", D0 - dt.timedelta(days=1))
    run(p, D0, now=_now(D0))
    antes = _one(adm, "select id from transactions where provider_tx_id = 'pend'")
    p.tx("chk", "pend", D0 - dt.timedelta(days=30))  # (3)/#51: mesma data e id, efetivada
    p.txs["chk"] = [t for t in p.txs["chk"] if t.id != "est"]  # (4): estorno
    s = run(p, D1, now=_now(D1))
    assert (s.updated, s.removed) == (1, 1)
    sql = "select id, status, removed_at is null from transactions where provider_tx_id = %s"
    assert _one(adm, sql, "pend") == (antes, "posted", True)
    assert _one(adm, sql, "est")[2] is False


@pytest.mark.parametrize(
    ("hoje", "dentro", "fora"),
    [(D0, dt.date(2023, 3, 1), dt.date(2023, 2, 28)),
     (dt.date(2024, 2, 29), dt.date(2023, 2, 28), dt.date(2023, 2, 27))],
)  # fmt: skip
def test_primeira_rodada_busca_doze_meses(
    adm: psycopg.Connection, hoje: dt.date, dentro: dt.date, fora: dt.date
) -> None:  # #25
    _user(adm, "i1")
    p = Scripted()
    p.account("i1", "chk")
    for d, nome in ((dentro, "dentro"), (fora, "fora")):
        p.tx("chk", nome, d)
    run(p, hoje, now=_now(hoje))
    assert p.since["chk"] == dentro
    assert _one(adm, "select array_agg(provider_tx_id) from transactions") == ["dentro"]


def test_cartao_novo_busca_doze_meses_e_a_conta_antiga_dez_dias(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("i1", "chk")
    p.tx("chk", "c1", D0 - dt.timedelta(days=2))
    run(p, D0, now=_now(D0))  # #47
    p.account("i1", "card", "credit_card")
    for m in range(6):
        p.tx("card", f"k{m}", D0 - dt.timedelta(days=30 * m + 1))
    run(p, D1, now=_now(D1))
    assert p.since == {"chk": D0 - dt.timedelta(days=10), "card": dt.date(2023, 3, 2)}
    assert _one(adm, "select count(*) from transactions where provider_tx_id like 'k%'") == 6
