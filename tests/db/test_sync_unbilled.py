"""Run with Postgres (A-T35, #293): competence month of a card purchase without a bill."""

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
from finapp.db.repos import categories, purchases
from finapp.providers.fake import FakeProvider
from finapp.sync import seed
from finapp.sync.runner import run
from finapp.web.routes.report import build_report

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
CARD, CHECKING = "acc-exemplo-cartao", "acc-exemplo-corrente"
TODAY = dt.date(2026, 11, 20)
NOV, DEC, JAN = dt.date(2026, 11, 1), dt.date(2026, 12, 1), dt.date(2027, 1, 1)


class Bank:
    """Synthetic fixtures in `dir`, rewritten before each run."""

    def __init__(self, dir: Path, adm: psycopg.Connection, user: uuid.UUID) -> None:
        self.dir, self.adm, self.user = dir, adm, user
        self.txs: dict[str, dict[str, Any]] = {}
        self.bills: dict[str, dict[str, Any]] = {}

    def tx(self, id: str, day: str, bill: str | None = None, account: str = CARD) -> None:
        self.txs[id] = {
            "id": id, "accountId": account, "date": f"{day}T12:00:00.000Z", "amount": 10.0,
            "description": "LOJA EXEMPLO", "category": None, "status": "POSTED", "type": "DEBIT",
            "creditCardMetadata": {"billId": bill} if bill else None,
        }  # fmt: skip

    def bill(self, id: str, due: str, close: str | None = None, total: float = 10.0) -> None:
        self.bills[id] = {"id": id, "dueDate": f"{due}T00:00:00.000Z", "totalAmount": total}
        if close:
            self.bills[id]["billClosingDate"] = f"{close}T00:00:00.000Z"

    def sync(self, today: dt.date = TODAY) -> None:
        (self.dir / "item.json").write_text((FIXTURES / "item.json").read_text(encoding="utf-8"))
        accounts = json.loads((FIXTURES / "accounts.json").read_text(encoding="utf-8"))["results"]
        parts = {
            "accounts": [a for a in accounts if a["id"] in (CARD, CHECKING)],
            "transactions_card": [t for t in self.txs.values() if t["accountId"] == CARD],
            "transactions_checking": [t for t in self.txs.values() if t["accountId"] == CHECKING],
            "bills": list(self.bills.values()),
            "loans": [],
        }
        for name, results in parts.items():
            (self.dir / f"{name}.json").write_text(json.dumps({"results": results}), "utf-8")
        self.adm.execute("update connections set provider_updated_at = null")  # never skipped
        now = dt.datetime.combine(today, dt.time(12), dt.UTC)
        assert run(FakeProvider(self.dir), today, now=now).connections_error == 0

    def month(self, id: str) -> dt.date:
        sql = "select competence_month from transactions where provider_tx_id = %s"
        row = self.adm.execute(sql, (id,)).fetchone()
        assert row is not None
        found: dt.date = row[0]
        return found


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


def test_estimate_in_the_first_run_and_checking_untouched(bank: Bank) -> None:
    bank.bill("nov", "2026-11-10", "2026-11-03")  # arrives in the same run as the purchases
    bank.tx("billed", "2026-10-20", bill="nov")
    bank.tx("open", "2026-11-15")
    bank.tx("next", "2026-12-04")  # after December's closing
    bank.tx("checking", "2026-11-15", account=CHECKING)
    bank.sync()
    assert (bank.month("billed"), bank.month("open")) == (NOV, DEC)
    assert (bank.month("next"), bank.month("checking")) == (JAN, NOV)


def test_without_a_closing_date_uses_ten_days_before(bank: Bank) -> None:
    bank.bill("nov", "2026-11-25")
    bank.tx("on", "2026-11-15")
    bank.tx("after", "2026-11-16")
    bank.sync()
    assert (bank.month("on"), bank.month("after")) == (NOV, DEC)


@pytest.mark.parametrize("order", [("oct", "nov"), ("nov", "oct")])
def test_reference_is_the_latest_bill_in_any_order(bank: Bank, order: tuple[str, str]) -> None:
    dates = {"oct": ("2026-10-10", "2026-10-01"), "nov": ("2026-11-10", "2026-11-06")}
    for id in order:
        bank.bill(id, *dates[id])
    bank.tx("open", "2026-11-05")  # October's interval would send it to December
    bank.sync()
    assert bank.month("open") == NOV


def test_withdrawn_bill_is_no_longer_the_reference(bank: Bank) -> None:
    bank.bill("wrong", "2026-11-28", "2026-11-20")
    bank.tx("open", "2026-11-15")
    bank.sync()
    assert bank.month("open") == NOV
    bank.bills.clear()
    bank.bill("right", "2026-11-10", "2026-11-03")
    bank.sync()
    assert bank.month("open") == DEC


def test_last_bill_withdrawn_undoes_the_estimate_outside_the_window(bank: Bank) -> None:
    bank.bill("nov", "2026-11-10", "2026-11-03")
    bank.tx("open", "2026-11-04")
    bank.sync()
    assert bank.month("open") == DEC
    bank.bills.clear()
    bank.txs.clear()
    bank.sync(dt.date(2026, 11, 30))
    assert bank.month("open") == NOV


def test_card_without_bills_keeps_the_purchase_month(bank: Bank) -> None:
    bank.tx("open", "2026-11-15")
    bank.sync()
    assert bank.month("open") == NOV


def test_reserved_bill_is_estimated_and_the_real_one_wins(bank: Bank) -> None:
    bank.bill("nov", "2026-11-10", "2026-11-03")
    bank.tx("open", "2026-11-15", bill="later")  # its bill is not listed yet
    bank.sync()
    assert bank.month("open") == DEC
    bank.bill("later", "2027-01-05", "2026-12-28")
    bank.sync()
    assert bank.month("open") == JAN


def test_stored_month_is_fixed_outside_the_window_and_stays(bank: Bank) -> None:
    bank.bill("nov", "2026-11-10", "2026-11-03")
    bank.tx("old", "2026-11-04")
    bank.tx("mine", "2026-11-04")
    bank.tx("reserved", "2026-11-04", bill="later")  # its bill never gets a due date
    bank.sync()
    with user_session(bank.user) as conn:
        leisure = next(c.id for c in categories.list_categories(conn) if c.name == "Lazer")
        row = bank.adm.execute("select id from transactions where provider_tx_id = 'mine'")
        purchases.correct_category(conn, row.fetchone()[0], leisure)  # type: ignore[index]
    # As the previous version stored it; the next runs no longer receive the postings.
    bank.adm.execute("update transactions set competence_month = %s", (NOV,))
    bank.txs.clear()
    sql = "select provider_tx_id, competence_month, category_id, category_source, removed_at"
    sql += " from transactions order by 1"
    bank.sync(dt.date(2026, 11, 30))
    after = bank.adm.execute(sql).fetchall()
    assert [r[1] for r in after] == [DEC, DEC, DEC]
    assert after[0][2:] == (leisure, "user", None)
    bank.sync(dt.date(2026, 11, 30))
    assert bank.adm.execute(sql).fetchall() == after


def test_report_leaves_the_open_bill_out_of_the_month(bank: Bank) -> None:
    bank.bill("nov", "2026-11-10", "2026-11-03")
    bank.tx("billed", "2026-10-20", bill="nov")
    bank.tx("open", "2026-11-15")
    bank.sync()
    with user_session(bank.user) as conn:
        report = build_report(conn, NOV)
    assert (report.total_spent, report.m2.diff) == (10, 0)
