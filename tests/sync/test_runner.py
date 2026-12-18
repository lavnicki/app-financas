"""Partes puras da rodada (A-T13a): janelas de busca (#25, #47, #51) e a regra de pular."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from finapp.db.repos.connections import Connection
from finapp.providers.base import ProviderItem
from finapp.sync.runner import account_since, months_back, should_skip

T1 = datetime(2026, 10, 31, 9, tzinfo=UTC)


@pytest.mark.parametrize(
    ("hoje", "meses", "esperado"),
    [
        (date(2024, 3, 1), 12, date(2023, 3, 1)),
        (date(2024, 2, 29), 12, date(2023, 2, 28)),  # 29/02/2023 não existe (#25)
        (date(2024, 3, 31), 1, date(2024, 2, 29)),
    ],
)
def test_meses_de_calendario(hoje: date, meses: int, esperado: date) -> None:
    assert months_back(hoje, meses) == esperado


@pytest.mark.parametrize(
    ("tem_historico", "sucesso", "pendente", "esperado"),
    [
        (False, T1, None, date(2025, 11, 2)),  # conta nova numa conexão sincronizada (#47)
        (True, None, None, date(2025, 11, 2)),  # nunca houve sucesso
        (True, T1, None, date(2026, 10, 21)),  # último sucesso menos 10 dias
        (True, T1, date(2026, 10, 1), date(2026, 10, 1)),  # pendência antiga recua (#51)
        (True, T1, date(2026, 10, 25), date(2026, 10, 21)),
    ],
)
def test_inicio_da_busca_por_conta(
    tem_historico: bool, sucesso: datetime | None, pendente: date | None, esperado: date
) -> None:
    assert account_since(date(2026, 11, 2), tem_historico, sucesso, pendente) == esperado


def _conexao(**campos: object) -> Connection:
    return Connection(
        id=uuid.uuid4(), user_id=uuid.uuid4(), provider="pluggy", provider_item_id="item-x",
        institution=None, status="ok", provider_updated_at=T1, last_success_at=T1,
        last_error=None, error_since=None, error_notified_at=None,
    ).model_copy(update=campos)  # fmt: skip


@pytest.mark.parametrize(
    ("campos", "data_item", "pula"),
    [
        ({}, T1, True),  # sucesso anterior, sem erro aberto e a mesma data
        ({"last_success_at": None}, T1, False),  # nunca importou (9)
        ({"last_success_at": None, "provider_updated_at": None}, None, False),  # datas nulas (9)
        ({"error_since": T1}, T1, False),  # episódio de erro aberto (11)
        ({}, None, False),  # data do item desconhecida
        ({}, datetime(2026, 11, 1, tzinfo=UTC), False),  # o item mudou
    ],
)
def test_pula_so_sem_duvida(campos: dict[str, Any], data_item: datetime | None, pula: bool) -> None:
    item = ProviderItem(id="item-x", institution="Banco", status="ok", updated_at=data_item)
    assert should_skip(_conexao(**campos), item) is pula
