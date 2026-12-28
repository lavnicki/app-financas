"""Run with Postgres (A-T39, #312): all the installments of a purchase share the key, so a corrected
category reaches them even when the bank's dates do not advance month by month."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.db.repos import purchases
from finapp.providers.fake import FakeProvider
from finapp.sync import seed
from finapp.sync.derive import Deriver
from finapp.sync.runner import run

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
CARD, OTHER = "acc-exemplo-cartao", "acc-exemplo-cartao-2"
TODAY = dt.date(2026, 12, 20)
BILLS = {"nov": "2026-11-10", "dec": "2026-12-10", "jan": "2027-01-10"}
# (number, date, bill): the 2nd in the month of the 1st; the pending one skips a month.
REAL = [(1, "2026-10-05", "nov"), (2, "2026-10-28", "dec"), (3, "2026-11-28", "jan")]
REAL += [(4, "2027-01-28", None)]
LATER = [(1, "2026-11-06", "dec"), (2, "2026-11-27", "jan"), (3, "2027-01-27", None)]


class Bank:
    """Synthetic fixtures in `dir`, rewritten before each run."""

    def __init__(self, dir: Path, adm: psycopg.Connection, user: uuid.UUID) -> None:
        self.dir, self.adm, self.user = dir, adm, user
        self.txs: dict[str, dict[str, Any]] = {}

    def tx(self, id: str, no: int, day: str, bill: str | None, account: str = CARD) -> None:
        self.txs[id] = {
            "id": id, "accountId": account, "date": f"{day}T12:00:00.000Z", "amount": 10.0,
            "description": "LOJA EXEMPLO", "category": None, "type": "DEBIT",
            "status": "POSTED" if bill else "PENDING",
            "creditCardMetadata": {"billId": bill, "installmentNumber": no, "totalInstallments": 5},
        }  # fmt: skip

    def purchase(self, name: str, days: list[Any], account: str = CARD) -> None:
        for no, day, bill in days:
            self.tx(f"{name}{no}", no, day, bill, account)

    def sync(self, full: bool = True) -> None:
        """`full`: the 12-month window; otherwise the short one, from the last success."""
        (self.dir / "item.json").write_text((FIXTURES / "item.json").read_text(encoding="utf-8"))
        accounts = json.loads((FIXTURES / "accounts.json").read_text(encoding="utf-8"))["results"]
        card = next(a for a in accounts if a["id"] == CARD)
        due = [
            {"id": b, "dueDate": f"{d}T00:00:00Z", "totalAmount": 10.0} for b, d in BILLS.items()
        ]
        parts = {
            "accounts": [card, card | {"id": OTHER}],
            "transactions_card": list(self.txs.values()),
            "transactions_checking": [],
            "bills": due,
            "loans": [],
        }
        for name, results in parts.items():
            (self.dir / f"{name}.json").write_text(json.dumps({"results": results}), "utf-8")
        last = "" if not full else ", last_success_at = null"
        self.adm.execute(f"update connections set provider_updated_at = null{last}")
        now = dt.datetime.combine(TODAY, dt.time(12), dt.UTC)
        assert run(FakeProvider(self.dir), TODAY, now=now).connections_error == 0

    def rows(self) -> dict[str, tuple[Any, ...]]:
        """id → (key, category, source)."""
        sql = "select t.provider_tx_id, t.purchase_key, c.name, t.category_source"
        sql += " from transactions t left join categories c on c.id = t.category_id"
        return {r[0]: tuple(r[1:]) for r in self.adm.execute(sql).fetchall()}

    def keys(self, name: str) -> set[str]:
        return {r[0] for id, r in self.rows().items() if id.startswith(name)}

    def found(self, name: str) -> list[str]:
        """Categories of the purchase, in order of number."""
        return [r[1] for id, r in sorted(self.rows().items()) if id.startswith(name)]

    def correct(self, id: str, category: str) -> None:
        sql = "select (select id from transactions where provider_tx_id = %s),"
        sql += " (select id from categories where name = %s and user_id = %s)"
        row = self.adm.execute(sql, (id, category, self.user)).fetchone()
        assert row is not None
        with user_session(self.user) as conn:
            assert purchases.correct_category(conn, row[0], row[1])


@pytest.fixture
def bank(db_url: str, migrated: list[str], tmp_path: Path) -> Iterator[Bank]:
    with psycopg.connect(db_url, autocommit=True) as adm:
        adm.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        u = uuid.uuid4()
        adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
        sql = "insert into connections (user_id, provider_item_id, status) values (%s, %s, 'ok')"
        adm.execute(sql, (u, "item-exemplo-1"))
        with user_session(u) as conn:
            seed.load(conn)
        yield Bank(tmp_path, adm, u)
        close_pool()


def test_real_dates_share_the_key_and_the_correction(bank: Bank) -> None:
    bank.purchase("a", REAL)
    bank.sync()
    assert len(bank.keys("a")) == 1
    bank.correct("a3", "Lazer")
    assert bank.found("a") == ["Lazer"] * 4
    before = bank.rows()
    bank.sync()
    assert bank.rows() == before  # an identical run changes nothing


@pytest.mark.parametrize("full", [True, False])
def test_stored_with_different_keys_are_joined_by_the_next_run(
    bank: Bank, monkeypatch: pytest.MonkeyPatch, full: bool
) -> None:
    bank.purchase("a", REAL)
    with monkeypatch.context() as m:
        m.setattr(Deriver, "group", lambda self, account_id: None)  # as before A-T39
        bank.sync()
    assert len(bank.keys("a")) > 1
    bank.correct("a1", "Lazer")
    bank.correct("a2", "Mercado")  # the latest direct edit wins
    if not full:  # the oldest ones are not even fetched
        bank.adm.execute("update transactions set status = 'posted'")
        bank.txs = {k: t for k, t in bank.txs.items() if k == "a4"}
        bank.txs["a4"]["status"] = "POSTED"
    bank.sync(full)
    assert len(bank.keys("a")) == 1
    assert bank.found("a") == ["Mercado"] * 4


@pytest.mark.parametrize("day", ["2026-12-15", "2027-01-05"])  # the 2nd: that of the pending one
def test_pending_replaced_by_a_posted_one_keeps_the_correction(bank: Bank, day: str) -> None:
    bank.purchase("a", [*REAL[:3], (4, "2027-01-05", None)])
    bank.sync()
    bank.correct("a1", "Lazer")
    bank.txs.pop("a4")
    bank.tx("a5", 4, day, "jan")
    for _ in range(2):
        bank.sync()
        rows = bank.rows()
        assert [rows[i][1] for i in ("a1", "a2", "a3", "a5")] == ["Lazer"] * 4
        assert rows["a4"][0] is None


def test_pending_that_comes_back_joins_its_purchase_again(bank: Bank) -> None:
    bank.purchase("a", REAL)
    bank.sync()
    bank.correct("a1", "Lazer")
    pending = bank.txs.pop("a4")
    bank.sync()
    assert bank.rows()["a4"][0] is None
    bank.txs["a4"] = pending
    bank.sync()
    assert (len(bank.keys("a")), bank.found("a")) == (1, ["Lazer"] * 4)


def test_pending_reversed_before_is_released(bank: Bank, monkeypatch: pytest.MonkeyPatch) -> None:
    bank.purchase("a", [(1, "2026-10-05", "nov"), (2, "2026-11-05", None)])
    with monkeypatch.context() as m:
        m.setattr(Deriver, "group", lambda self, account_id: None)  # as before A-T39
        bank.sync()
        bank.txs.pop("a2")
        bank.tx("a3", 2, "2026-11-05", "dec")
        bank.sync()
    assert len(bank.keys("a")) == 1  # the reversed one makes it ambiguous
    bank.correct("a1", "Lazer")
    assert bank.rows()["a3"][1] != "Lazer"
    bank.sync()
    assert (bank.rows()["a2"][0], bank.rows()["a3"][1]) == (None, "Lazer")


def test_equal_purchases_of_the_same_day_stay_ambiguous(bank: Bank) -> None:
    bank.purchase("a", REAL)
    bank.purchase("b", REAL)
    bank.sync()
    bank.correct("a1", "Lazer")
    assert bank.keys("a") == bank.keys("b")
    assert [i for i, r in bank.rows().items() if r[1] == "Lazer"] == ["a1"]


def test_equal_purchases_apart_and_another_card_do_not_mix(bank: Bank) -> None:
    bank.purchase("a", REAL)
    bank.purchase("b", LATER)
    bank.purchase("c", REAL, OTHER)
    bank.sync()
    assert [len(bank.keys(n)) for n in "abc"] == [1, 1, 1]
    assert len(bank.keys("")) == 3
    bank.correct("a4", "Lazer")
    assert bank.found("a") == ["Lazer"] * 4
    assert "Lazer" not in bank.found("b") + bank.found("c")


def test_another_user_does_not_change(bank: Bank) -> None:
    bank.purchase("a", REAL)
    bank.sync()
    other = uuid.uuid4()
    bank.adm.execute(
        "insert into users (id, email) values (%s, %s)", (other, f"{other.hex}@example.com")
    )
    sql = "insert into connections (user_id, provider_item_id, status) values (%s, 'other', 'ok')"
    bank.adm.execute(sql + " returning id", (other,))
    # The same purchase, stored for the other user with different keys.
    sql = "insert into accounts (user_id, connection_id, provider_account_id, kind)"
    sql += " select user_id, id, %s, 'credit_card' from connections where user_id = %s"
    bank.adm.execute(sql, (CARD, other))
    sql = "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status,"
    sql += " merchant_norm, installment_no, installment_total, purchase_key)"
    sql += " select a.user_id, a.id, 'other' || t.provider_tx_id, t.date, t.amount, t.status,"
    sql += " t.merchant_norm, t.installment_no, t.installment_total, 'key' || t.installment_no"
    sql += " from transactions t, accounts a where a.user_id = %s and t.user_id = %s"
    bank.adm.execute(sql, (other, bank.user))
    before = {i: r for i, r in bank.rows().items() if i.startswith("other")}
    with user_session(bank.user) as conn:
        row = conn.execute("select id from accounts where provider_account_id = %s", (CARD,))
        account = row.fetchone()
        assert account is not None
        deriver = Deriver(conn, TODAY)
        deriver.group(account[0])
        deriver.flush()
    bank.correct("a1", "Lazer")
    assert len(before) == 4
    assert {i: r for i, r in bank.rows().items() if i.startswith("other")} == before
    assert bank.found("a") == ["Lazer"] * 4
