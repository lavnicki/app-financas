"""Tela /relatorio em `finapp.web.main:app` (A-T21; M1, M2, NF10)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.db.repos.accounts import Bill
from finapp.db.repos.transactions import Transaction
from finapp.web import deps
from finapp.web.deps import CurrentUser, app_settings, current_user
from finapp.web.routes import report

USER, CARTAO, CORRENTE = uuid4(), uuid4(), uuid4()
OK, FALTA = uuid4(), uuid4()  # fatura que concilia e fatura com uma linha a menos
VENC = date(2026, 11, 10)


def _tx(valor: str, dia: date, conta=CARTAO, **kw: Any) -> Transaction:  # type: ignore[no-untyped-def]
    base: dict[str, Any] = {
        "provider_tx_id": str(uuid4()), "date": dia, "amount": Decimal(valor),
        "description": "COMPRA", "provider_category": None, "status": "posted",
        "id": uuid4(), "user_id": USER, "account_id": conta, "merchant_norm": None,
        "competence_month": date(2026, 11, 1) if conta == CARTAO else None,
        "purchase_key": None, "category_id": None, "category_source": "map",
        "internal_kind": None, "internal_source": None, "internal_pair_id": None,
        "removed_at": None,
    }  # fmt: skip
    return Transaction(**(base | kw))


def _bill(id, total: str) -> Bill:  # type: ignore[no-untyped-def]
    return Bill(
        id=id, user_id=USER, account_id=CARTAO, provider_bill_id=str(id), close_date=None,
        due_date=VENC, total_amount=Decimal(total),
    )  # fmt: skip


def _cliente(monkeypatch: pytest.MonkeyPatch, dados: list[Transaction], faturas: list[Bill]):  # type: ignore[no-untyped-def]
    contas = [
        SimpleNamespace(id=CARTAO, kind="credit_card"),
        SimpleNamespace(id=CORRENTE, kind="checking"),
    ]
    monkeypatch.setattr(report.accounts, "list_accounts", lambda conn: contas)
    monkeypatch.setattr(
        report.accounts, "list_bills", lambda conn, a: [b for b in faturas if b.account_id == a]
    )
    monkeypatch.setattr(
        report.transactions,
        "list_month",
        lambda conn, m: [t for t in dados if (t.competence_month or t.date.replace(day=1)) == m],
    )
    monkeypatch.setattr(
        report.transactions, "list_by_bill", lambda conn, a, b: [t for t in dados if t.bill_id == b]
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    main.app.dependency_overrides[app_settings] = lambda: Settings(env="prod", db_url="x")
    main.app.dependency_overrides[current_user] = lambda: CurrentUser(id=USER)
    main.app.dependency_overrides[deps.db_session] = lambda: "conn"
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_aviso_so_da_fatura_que_diverge(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dados = [
        _tx("-1000", date(2026, 11, 2), bill_id=OK),
        _tx("-1234.56", date(2026, 11, 3), bill_id=FALTA),
    ]
    _cliente(monkeypatch, dados, [_bill(OK, "1000"), _bill(FALTA, "1500")])
    r = client.get("/relatorio?mes=2026-11")
    assert r.status_code == 200
    assert '<strong id="total">R$ 2.234,56</strong>' in r.text  # 1000 + 1234,56
    assert f"fatura {FALTA}" in r.text
    assert f"fatura {OK}" not in r.text
    assert "diferença R$ 265,44" in r.text  # 1500 - 1234,56


def test_m1_sem_dados_e_com_dados(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _cliente(monkeypatch, [], [])
    assert "Sem dados" in client.get("/relatorio?mes=2026-11").text
    dados = [_tx("-10", date(2026, 11, 2), category_source="user")] + [
        _tx("-10", date(2026, 11, 2)) for _ in range(4)
    ]
    _cliente(monkeypatch, dados, [])
    r = client.get("/relatorio?mes=2026-11")
    assert "20% corrigidas" in r.text
    assert "Sem dados" not in r.text
    assert 'id="m1" data-meta="fora"' in r.text


def test_m2_dentro_e_fora_da_meta(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pag = _tx("-100", VENC, conta=CORRENTE, provider_category="Credit card payment")
    compra = _tx("-100", date(2026, 11, 2), bill_id=OK)
    marcado = pag.model_copy(update={"internal_kind": "bill_payment", "internal_source": "auto"})
    _cliente(monkeypatch, [compra, marcado], [_bill(OK, "100")])
    dentro = client.get("/relatorio?mes=2026-11").text
    assert 'id="m2" data-meta="ok"' in dentro
    desfeita = pag.model_copy(update={"internal_source": "user"})
    _cliente(monkeypatch, [compra, desfeita], [_bill(OK, "100")])
    fora = client.get("/relatorio?mes=2026-11").text
    assert 'id="m2" data-meta="fora"' in fora
    assert "Diferença: R$ 100,00" in fora
    assert "App: R$ 200,00" in fora
    assert "Faturas e débitos: R$ 100,00" in fora


@pytest.mark.parametrize("mes", ["2026-13", "2026-00", "2026/11", "2026-11-99", "abc", ""])
def test_mes_invalido_400(client: TestClient, mes: str) -> None:
    assert client.get("/relatorio", params={"mes": mes}).status_code == 400
