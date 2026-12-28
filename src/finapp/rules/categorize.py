"""Ordem de decisão da categoria (R6, R7, ADR-05). Pura: sem I/O e sem relógio."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

Source = Literal["map", "rule", "user", "default", "installment"]
# Manual (`user`) ou herdada de outra parcela (`installment`): a rodada nunca sobrescreve.
PROTECTED: frozenset[Source] = frozenset({"user", "installment"})


@dataclass(frozen=True)
class CategoryState:
    category_id: UUID | None
    source: Source | None


@dataclass(frozen=True)
class Decision:
    category_id: UUID | None
    """Só é `None` quando mantém uma transação protegida que já estava sem categoria."""
    source: Source


@dataclass(frozen=True)
class RuleUpsert:
    merchant_norm: str
    category_id: UUID


class TxView(Protocol):
    @property
    def id(self) -> UUID: ...
    @property
    def merchant_norm(self) -> str | None: ...
    @property
    def category_source(self) -> Source | None: ...
    @property
    def date(self) -> dt.date: ...
    @property
    def competence_month(self) -> dt.date | None: ...


def _lookup(mapa: Mapping[str, UUID], provider_category: str) -> UUID | None:
    """The bank does not always write a category in the case of the map (A-T40)."""
    if provider_category in mapa:
        return mapa[provider_category]
    nome = provider_category.casefold()
    return next((c for p, c in mapa.items() if p.casefold() == nome), None)


def decide(
    current: CategoryState,
    merchant_norm: str,
    provider_category: str | None,
    user_rules: Mapping[str, UUID],
    user_map: Mapping[str, UUID],
    global_map: Mapping[str, UUID],
    fallback: UUID,
) -> Decision:
    """Manual > regra > mapa do usuário > mapa global > fallback."""
    if current.source in PROTECTED:
        return Decision(current.category_id, current.source)
    # Descrição que normaliza para vazio não identifica um estabelecimento.
    if merchant_norm and merchant_norm in user_rules:
        return Decision(user_rules[merchant_norm], "rule")
    if provider_category is not None:
        for mapa in (user_map, global_map):
            if (destino := _lookup(mapa, provider_category)) is not None:
                return Decision(destino, "map")
    return Decision(fallback, "default")


def rule_from_correction(merchant_norm: str, category_id: UUID) -> RuleUpsert:
    return RuleUpsert(merchant_norm, category_id)


def reapply(rule: RuleUpsert, txs: Iterable[TxView], today: dt.date) -> list[UUID]:
    """Ids a recategorizar: mesmo estabelecimento, não protegidas, com competência (sem ela,
    a data) no mês de `today` ou depois."""
    if not rule.merchant_norm:
        return []
    inicio = today.replace(day=1)
    return [
        tx.id
        for tx in txs
        if tx.merchant_norm == rule.merchant_norm
        and tx.category_source not in PROTECTED
        and (tx.competence_month or tx.date) >= inicio
    ]
