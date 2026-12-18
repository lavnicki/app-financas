"""Tela /relatorio em `finapp.web.main:app` (A-T21b; M1, M2, NF10)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.rules.report import BillCheck, MonthCheck, MonthReport
from finapp.web import deps
from finapp.web.deps import CurrentUser, app_settings, current_user
from finapp.web.routes import report

OK, FALTA = uuid4(), uuid4()  # fatura que concilia e fatura com uma linha a menos


def _rel(taxa: str | None = "0.2", diff: str = "-665.44") -> MonthReport:
    return MonthReport(
        total_spent=Decimal("1700.00"),  # distinto de app_side, statement_side, diff e das faturas
        correction_rate=None if taxa is None else Decimal(taxa),
        reconciliation=[
            BillCheck(OK, Decimal(1000), Decimal(1000), Decimal(0)),
            BillCheck(FALTA, Decimal(1500), Decimal("1234.56"), Decimal("265.44")),
        ],
        m2=MonthCheck(Decimal("1884.56"), Decimal("2550.00"), Decimal(diff)),
    )


@pytest.fixture
def abrir(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[MonthReport], TestClient]]:
    main.app.dependency_overrides[app_settings] = lambda: Settings(env="prod", db_url="x")
    main.app.dependency_overrides[current_user] = lambda: CurrentUser(id=uuid4())
    main.app.dependency_overrides[deps.db_session] = lambda: "conn"

    def _abrir(rep: MonthReport) -> TestClient:
        monkeypatch.setattr(report, "build_report", lambda conn, mes: rep)
        return TestClient(main.app)

    yield _abrir
    main.app.dependency_overrides.clear()


def test_aviso_so_da_fatura_que_diverge(abrir: Callable[[MonthReport], TestClient]) -> None:
    r = abrir(_rel()).get("/relatorio?mes=2026-11")
    assert r.status_code == 200
    assert f"fatura {FALTA}" in r.text
    assert f"fatura {OK}" not in r.text
    assert "diferença R$ 265,44" in r.text


def test_total_e_os_dois_lados_de_m2_tem_valores_proprios(
    abrir: Callable[[MonthReport], TestClient],
) -> None:
    t = abrir(_rel()).get("/relatorio?mes=2026-11").text
    assert '<strong id="total">R$ 1.700,00</strong>' in t
    assert "App: R$ 1.884,56" in t
    assert "Faturas e débitos: R$ 2.550,00" in t
    assert "Diferença: R$ -665,44" in t


def test_m1_sem_dados_e_com_dados(abrir: Callable[[MonthReport], TestClient]) -> None:
    assert "Sem dados" in abrir(_rel(None)).get("/relatorio?mes=2026-11").text
    r = abrir(_rel("0.2")).get("/relatorio?mes=2026-11")
    assert "20% corrigidas" in r.text
    assert 'id="m1" data-meta="fora"' in r.text
    assert 'id="m1" data-meta="ok"' in abrir(_rel("0.1")).get("/relatorio?mes=2026-11").text


def test_m2_dentro_e_fora_da_meta(abrir: Callable[[MonthReport], TestClient]) -> None:
    assert 'id="m2" data-meta="ok"' in abrir(_rel(diff="0")).get("/relatorio?mes=2026-11").text
    assert 'id="m2" data-meta="fora"' in abrir(_rel()).get("/relatorio?mes=2026-11").text


@pytest.mark.parametrize("mes", ["2026-13", "2026-00", "2026/11", "2026-11-99", "abc", ""])
def test_mes_invalido_400(abrir: Callable[[MonthReport], TestClient], mes: str) -> None:
    assert abrir(_rel()).get("/relatorio", params={"mes": mes}).status_code == 400
