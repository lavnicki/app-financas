"""Normalização da descrição da transação em `merchant_norm` (R7, ADR-05)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from pathlib import Path

import yaml

_DATA_COM_ANO = re.compile(r"(?<![\d/])\d{2}/\d{2}/(?:\d{4}|\d{2})(?![\d/])")
_NUMERO_LONGO = re.compile(r"\d{4,}")
_PARCELA_MARCADA = re.compile(r"\bPARC\s*\d{1,2}/\d{1,2}(?![\d/])")
_PARCELA_FINAL = re.compile(r"(?:^|\s)\d{1,2}/\d{1,2}\s*$")
_DATA = re.compile(r"(?<![\d/])\d{2}/\d{2}(?![\d/])")


def _canonico(texto: str) -> str:
    """Maiúsculas, sem acento e com cada sequência de espaços reduzida a um só."""
    decomposto = unicodedata.normalize("NFKD", texto.upper())
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sem_acento)


def normalize(description: str, prefixes: Sequence[str]) -> str:
    """Devolve o nome do estabelecimento sem prefixos, parcela, datas e números longos."""
    texto = _canonico(description).strip()

    # O mais longo primeiro; repete porque prefixos vêm empilhados ("PIX MP*...").
    candidatos = sorted((p for p in map(_canonico, prefixes) if p), key=len, reverse=True)
    while prefixo := next((p for p in candidatos if texto.startswith(p)), None):
        texto = texto.removeprefix(prefixo).lstrip()

    # A ordem importa: a data com ano sai antes de o ano virar "número longo", e a parcela
    # sai antes de `dd/mm` para não sobrar o "PARC".
    for padrao in (_DATA_COM_ANO, _NUMERO_LONGO, _PARCELA_MARCADA, _PARCELA_FINAL, _DATA):
        texto = padrao.sub(" ", texto)

    return _canonico(texto).strip()


def load_prefixes(path: str | Path) -> list[str]:
    """Lê a lista de prefixos do YAML. Única leitura de arquivo do módulo; `normalize` é pura."""
    dados = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(dados, list) or not all(isinstance(item, str) for item in dados):
        raise ValueError(f"{path}: esperada uma lista de textos")
    return dados
