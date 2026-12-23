"""Formatação da camada web: moeda, datas no fuso do usuário e mês da URL (#151, #154, #196).

Convenção de fuso: o banco guarda UTC; tudo que a tela mostra ou decide por "hoje" usa
America/Sao_Paulo.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _fuso() -> tzinfo:
    try:
        return ZoneInfo("America/Sao_Paulo")
    except ZoneInfoNotFoundError:  # sem tzdata no sistema: o Brasil não tem horário de verão
        return timezone(timedelta(hours=-3))


FUSO = _fuso()


def agora() -> datetime:
    return datetime.now(UTC)


def hoje() -> date:
    return agora().astimezone(FUSO).date()


def brl(valor: Decimal | None) -> str:
    if valor is None:
        return "não informado"
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def brl_sinal(valor: Decimal) -> str:
    """Variação com sinal explícito: `+R$ 150,00`, `-R$ 40,00` (zero sem sinal)."""
    sinal = "+" if valor > 0 else "-" if valor < 0 else ""
    return sinal + brl(abs(valor))


def local(valor: datetime | date) -> date | datetime:
    """Datas puras ficam como estão; instantes passam para o fuso local."""
    if isinstance(valor, datetime) and valor.tzinfo is not None:
        return valor.astimezone(FUSO)
    return valor


def data_br(valor: datetime | date) -> str:
    return local(valor).strftime("%d/%m/%Y")


def datahora_br(valor: datetime) -> str:
    return local(valor).strftime("%d/%m/%Y %H:%M")


def quando(valor: datetime) -> str:
    """Data curta com hora; o ano só aparece quando não é o corrente."""
    dia = local(valor)
    return dia.strftime("%d/%m %H:%M" if dia.year == hoje().year else "%d/%m/%Y %H:%M")


MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)  # fmt: skip


def mes_nome(valor: date) -> str:
    return MESES[valor.month - 1]


def mes_de(valor: str | None) -> date:
    """`AAAA-MM` (já validado) → dia 1; sem valor, o mês corrente no fuso local."""
    if valor:
        return date(int(valor[:4]), int(valor[5:7]), 1)
    return hoje().replace(day=1)
