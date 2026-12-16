"""Normalização de estabelecimento (A-T9, R7). Todas as descrições são fictícias."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from finapp.rules.merchant import normalize

CONFIG = Path(__file__).resolve().parents[2] / "config" / "merchant_prefixes.yaml"
PREFIXOS = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("descricao", "esperado"),
    [
        ("PAG*JoaoRestaurante 03/12", "JOAORESTAURANTE"),
        ("", ""),
        ("   ", ""),
        ("Padaria São José", "PADARIA SAO JOSE"),
        ("mp*Açougue", "ACOUGUE"),
        ("PG *Livraria", "LIVRARIA"),
        ("PG   *Livraria", "LIVRARIA"),
        ("IFD*Lanches", "LANCHES"),
        ("PIX Maria Ficticia", "MARIA FICTICIA"),
        ("EC *Mercadinho", "MERCADINHO"),
        ("PAYPAL *Jogos", "JOGOS"),
        ("DL*Corridas", "CORRIDAS"),
        ("PIX MP*Banca", "BANCA"),
        ("Loja PAG*Centro", "LOJA PAG*CENTRO"),
        ("PIXEL STUDIO", "PIXEL STUDIO"),
        ("Loja Azul PARC 03/12", "LOJA AZUL"),
        ("Loja Azul PARC03/12", "LOJA AZUL"),
        ("Loja Azul PARC 3/12 CENTRO", "LOJA AZUL CENTRO"),
        ("Loja Azul 3/12", "LOJA AZUL"),
        ("Loja Azul 3/12 123456", "LOJA AZUL"),
        ("Posto 15/08 Norte", "POSTO NORTE"),
        ("Posto 15/08/2026", "POSTO"),
        ("Posto 15/08/26", "POSTO"),
        ("Mercado 1234", "MERCADO"),
        ("Mercado 987654321 Sul", "MERCADO SUL"),
        ("Bar 123", "BAR 123"),
        ("Loja 24/7 Express", "LOJA 24/7 EXPRESS"),
        ("  Cafe \t  da\n Praca  ", "CAFE DA PRACA"),
        ("PAG*", ""),
        ("Loja 3/12 15/08", "LOJA"),
        ("Loja PARC 03/12 15/08", "LOJA"),
        ("PIX ", ""),
        ("  pix   ", ""),
        ("MP*PIX ", ""),
    ],
)
def test_normalize(descricao: str, esperado: str) -> None:
    assert normalize(descricao, PREFIXOS) == esperado


def test_prefixos_passam_pela_mesma_normalizacao() -> None:
    assert normalize("Cartão*Loja", ["cartão*"]) == "LOJA"


def test_prefixo_mais_longo_vence_e_vazio_e_ignorado() -> None:
    assert normalize("PAG**Loja", ["", "PAG*", "PAG**"]) == "LOJA"


def test_sem_prefixos() -> None:
    assert normalize("PAG*Loja", []) == "PAG*LOJA"


def test_prefixos_iniciais() -> None:
    assert PREFIXOS == ["PAG*", "MP*", "PG *", "IFD*", "PIX ", "EC *", "PAYPAL *", "DL*"]
