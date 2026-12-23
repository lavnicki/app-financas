"""Fuso da camada web: "hoje" é o dia em America/Sao_Paulo, não o do servidor (UTC)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from finapp.web import format as fmt
from finapp.web.routes import transactions


def test_hoje_usa_o_fuso_de_sao_paulo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2026, 3, 1, 2, 0, tzinfo=UTC))
    assert fmt.hoje() == date(2026, 2, 28)  # 23h de 28/02 em São Paulo


def test_quando_mostra_o_ano_so_se_nao_for_o_corrente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2027, 1, 1, 2, 0, tzinfo=UTC))
    # 02:00 UTC de 01/01 ainda é 31/12 em São Paulo: o ano corrente é 2026
    assert fmt.quando(datetime(2026, 12, 17, 12, 0, tzinfo=UTC)) == "17/12 09:00"
    assert fmt.quando(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)) == "01/01/2027 09:00"
    assert fmt.quando(datetime(2026, 1, 1, 1, 0, tzinfo=UTC)) == "31/12/2025 22:00"


def test_correcao_de_categoria_usa_o_hoje_do_fuso() -> None:
    assert transactions.hoje is fmt.hoje  # sem `date.today()` (UTC no servidor)
