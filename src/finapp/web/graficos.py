"""Geometria dos gráficos em SVG das telas (A-T32). Puro: a CSP não deixa usar `style=`."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

LARGURA = 310.0
ALTURA = 80.0
MINIMO = 2.0  # dia sem gasto: um traço, para a escala do mês continuar visível


@dataclass(frozen=True)
class Barra:
    dia: int
    valor: Decimal
    x: float
    y: float
    largura: float
    altura: float
    hoje: bool


def parte(valor: Decimal, total: Decimal) -> float:
    """Percentual de 0 a 100 de `valor` em `total`; total zero vale 0."""
    return round(float(valor / total * 100), 1) if total > 0 else 0.0


def barras(dias: Sequence[Decimal], hoje: int | None = None) -> list[Barra]:
    """Uma barra por dia, com altura proporcional ao maior gasto do mês."""
    maior = max(dias, default=Decimal(0))
    passo = LARGURA / max(len(dias), 1)
    saida = []
    for i, valor in enumerate(dias):
        h = max(MINIMO, ALTURA * parte(valor, maior) / 100)
        saida.append(
            Barra(
                dia=i + 1,
                valor=valor,
                x=round(i * passo + passo * 0.12, 2),
                y=round(ALTURA - h, 2),
                largura=round(passo * 0.76, 2),
                altura=round(h, 2),
                hoje=i + 1 == hoje,
            )
        )
    return saida
