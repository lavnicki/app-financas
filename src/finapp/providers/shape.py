"""Forma dos dados do provedor, sem nenhum valor (A-T8, RK2). Puro, exceto `collect`, que lê."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from typing import Any

from finapp.providers.base import DataProvider

# Chave fora deste formato pode ser um dado (id, nome, e-mail) usado como chave.
_CHAVE = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,39}")
CHAVE_OMITIDA = "<chave>"
_TIPOS = {bool: "bool", int: "int", float: "float", type(None): "null"}


def _texto(valor: str) -> str:
    """`str`, ou o formato de data: dia, instante com fuso ou instante sem fuso (#98)."""
    if not re.match(r"\d{4}-\d{2}-\d{2}", valor):
        return "str"
    try:
        instante = dt.datetime.fromisoformat(valor)
    except ValueError:
        return "str"
    if len(valor) == 10:
        return "str:data"
    return "str:instante sem fuso" if instante.tzinfo is None else "str:instante com fuso"


def _unir(formas: list[Any]) -> Any:
    """Junta as formas de um mesmo lugar: une as chaves, e tipos diferentes viram `a|b`."""
    dicts = [f for f in formas if isinstance(f, dict)]
    listas = [f for f in formas if isinstance(f, list)]
    tipos = {t for f in formas if isinstance(f, str) for t in f.split("|")}
    unidas: list[Any] = []
    if dicts:
        chaves = sorted({k for d in dicts for k in d})
        # `ausente`: a chave não veio em todos os registros.
        unidas.append({k: _unir([d.get(k, "ausente") for d in dicts]) for k in chaves})
    if listas:
        itens = [i for lista in listas for i in lista]
        unidas.append([_unir(itens)] if itens else [])
    if not unidas:
        return "|".join(sorted(tipos))
    if tipos:
        unidas.append("|".join(sorted(tipos)))
    return unidas[0] if len(unidas) == 1 else {"<um de>": unidas}


def shape(obj: object) -> Any:
    """Troca todo valor pelo nome do tipo. Uma lista vira um elemento com a união dos seus itens."""
    if isinstance(obj, dict):
        campos: dict[str, list[Any]] = {}
        for chave, valor in obj.items():
            nome = chave if isinstance(chave, str) and _CHAVE.fullmatch(chave) else CHAVE_OMITIDA
            campos.setdefault(nome, []).append(shape(valor))
        return {nome: _unir(formas) for nome, formas in campos.items()}
    if isinstance(obj, list):
        return [_unir([shape(item) for item in obj])] if obj else []
    if isinstance(obj, str):
        return _texto(obj)
    return _TIPOS.get(type(obj), "outro")


def collect(
    provider: DataProvider, item_ids: Iterable[str], since: dt.date
) -> dict[str, list[dict[str, Any]]]:
    """Registros brutos por endpoint, como a rodada os lê. Contêm dados reais: só para `shape`."""
    brutos: dict[str, list[dict[str, Any]]] = {
        nome: []
        for nome in ("accounts", "transactions_checking", "transactions_card", "bills", "loans")
    }
    for item_id in item_ids:
        for conta in provider.list_accounts(item_id):
            brutos["accounts"].append(conta.raw)
            cartao = conta.kind == "credit_card"
            destino = "transactions_card" if cartao else "transactions_checking"
            brutos[destino] += [t.raw for t in provider.list_transactions(conta.id, since)]
            if cartao:
                brutos["bills"] += [b.raw for b in provider.list_bills(conta.id)]
        brutos["loans"] += [e.raw for e in provider.list_loans(item_id)]
    return brutos
