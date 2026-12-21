"""Configuração da categorização na rodada (A-T13b; R6, R7, ADR-05): os YAML de `config/`, com as
chaves resolvidas por `default_ids` (nunca pelo nome). Só as escolhas do usuário ficam no banco."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml

from finapp.db.repos import categories, rules
from finapp.rules import merchant

CONFIG = Path(__file__).resolve().parents[3] / "config"


@cache
def _yaml(nome: str) -> Any:
    return yaml.safe_load((CONFIG / nome).read_text(encoding="utf-8"))


def default_categories() -> dict[str, str]:
    return {str(k): str(v) for k, v in _yaml("default_categories.yaml").items()}


def normalize(description: str | None) -> str | None:
    prefixos = [str(p) for p in _yaml("merchant_prefixes.yaml")]
    return None if description is None else merchant.normalize(description, prefixos)


@dataclass(frozen=True)
class Seed:
    rules: dict[str, UUID]
    user_map: dict[str, UUID]
    global_map: dict[str, UUID]  # `provider_category_map.yaml`, chave → id ativo
    fallback: UUID


def load(conn: Any) -> Seed:
    """Garante as categorias padrão (1ª conexão) e lê regras, mapas e o fallback ativos."""
    categories.ensure_defaults(conn, default_categories())
    ids = categories.default_ids(conn)
    mapa = _yaml("provider_category_map.yaml").items()
    return Seed(
        rules={r.merchant_norm: r.category_id for r in rules.list_rules(conn)},
        user_map=categories.user_provider_map(conn),
        global_map={str(p): ids[k] for p, k in mapa if k in ids},
        fallback=ids[categories.FALLBACK_KEY],
    )
