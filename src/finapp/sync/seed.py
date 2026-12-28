"""Configuração da categorização na rodada (A-T13b; R6, R7, ADR-05): os YAML de `config/`, com as
chaves resolvidas por `default_ids` (nunca pelo nome). Só as escolhas do usuário ficam no banco."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import Any
from uuid import UUID

import yaml

from finapp.config import config_dir
from finapp.db.repos import categories, rules, transactions
from finapp.rules import merchant

# Chaves criadas depois da 1ª versão da lista: valem também para o que já foi importado (A-T33).
NOVAS = frozenset({"pix_transferencias", "boletos", "financiamentos", "servicos"})


@cache
def _yaml(nome: str) -> Any:
    return yaml.safe_load((config_dir() / nome).read_text(encoding="utf-8"))


def normalize(description: str | None) -> str | None:
    prefixos = [str(p) for p in _yaml("merchant_prefixes.yaml")]
    return None if description is None else merchant.normalize(description, prefixos)


@dataclass(frozen=True)
class Seed:
    rules: dict[str, UUID]
    user_map: dict[str, UUID]
    global_map: dict[str, UUID]  # `provider_category_map.yaml`, chave → id ativo
    fallback: UUID


def _defaults(conn: Any) -> tuple[dict[str, UUID], dict[str, UUID]]:
    """Ensures the default categories: (key → active id, provider category → active id)."""
    padrao = {str(k): str(v) for k, v in _yaml("default_categories.yaml").items()}
    categories.ensure_defaults(conn, padrao)
    ids = categories.default_ids(conn)
    mapa = _yaml("provider_category_map.yaml").items()
    return ids, {str(p): ids[k] for p, k in mapa if k in ids}


def load(conn: Any) -> Seed:
    """Garante as categorias padrão (1ª conexão) e lê regras, mapas e o fallback ativos."""
    ids, global_map = _defaults(conn)
    return Seed(
        rules={r.merchant_norm: r.category_id for r in rules.list_rules(conn)},
        user_map=categories.user_provider_map(conn),
        global_map=global_map,
        fallback=ids[categories.FALLBACK_KEY],
    )


def move_from_outros(conn: Any) -> int:
    """Leva às categorias `NOVAS` o que o app tinha posto em Outros (A-T33), menos o que resolve
    para o fallback (chave arquivada ou juntada nele). What no map covered before (source
    `default`) goes to any category that the map covers now (A-T40)."""
    (ids, global_map), mapa = _defaults(conn), _yaml("provider_category_map.yaml").items()
    fallback = ids[categories.FALLBACK_KEY]
    destinos = {p: c for p, c in global_map.items() if c != fallback}
    novos = {p: destinos[p] for p, k in mapa if k in NOVAS and p in destinos}
    movidas = transactions.move_mapped(conn, novos)
    return movidas + transactions.move_mapped(conn, destinos, "default")
