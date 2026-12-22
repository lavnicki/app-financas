"""Fuso da camada web: "hoje" é o dia em America/Sao_Paulo, não o do servidor (UTC)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from finapp.web import format as fmt
from finapp.web.routes import transactions


def test_hoje_usa_o_fuso_de_sao_paulo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2026, 3, 1, 2, 0, tzinfo=UTC))
    assert fmt.hoje() == date(2026, 2, 28)  # 23h de 28/02 em São Paulo


def test_correcao_de_categoria_usa_o_hoje_do_fuso() -> None:
    assert transactions.hoje is fmt.hoje  # sem `date.today()` (UTC no servidor)
