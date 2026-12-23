"""Geometria dos gráficos em SVG das telas (A-T32). Puro: a CSP não deixa usar `style=`."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from itertools import accumulate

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


def curvas(*series: Sequence[Decimal]) -> list[str]:
    """`points` da soma acumulada de cada série, na mesma escala; o eixo x tem sempre 31 dias."""
    somas = [list(accumulate(dias)) for dias in series]
    maior = max((s[-1] for s in somas if s), default=Decimal(0))
    util = ALTURA - 2 * MINIMO  # margem para o traço não ser cortado
    return [
        " ".join(
            f"{MINIMO + i * (LARGURA - 2 * MINIMO) / 30:.1f},"
            f"{ALTURA - MINIMO - util * parte(v, maior) / 100:.1f}"
            for i, v in enumerate(soma)
        )
        for soma in somas
    ]
