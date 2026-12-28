"""Ordem de decisão, reaplicação e arquivos de categorias (A-T12; R6, R7, ADR-05)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import yaml

from finapp.rules.categorize import (
    CategoryState,
    Decision,
    RuleUpsert,
    Source,
    decide,
    reapply,
    rule_from_correction,
)

CONFIG = Path(__file__).resolve().parents[2] / "config"
ATUAL, REGRA, USUARIO, GLOBAL, OUTROS = (UUID(int=n) for n in range(1, 6))
HOJE = date(2026, 3, 15)


def _decide(current: CategoryState, merchant: str, provider: str | None) -> Decision:
    return decide(
        current,
        merchant,
        provider,
        user_rules={"LOJA": REGRA, "": REGRA},
        user_map={"Groceries": USUARIO},
        global_map={"Groceries": GLOBAL, "Travel": GLOBAL},
        fallback=OUTROS,
    )


@pytest.mark.parametrize("source", ["user", "installment"])
def test_edicao_protegida_e_mantida(source: Source) -> None:
    assert _decide(CategoryState(ATUAL, source), "LOJA", "Groceries") == Decision(ATUAL, source)


@pytest.mark.parametrize(
    ("merchant", "provider", "esperado"),
    [
        ("LOJA", "Groceries", Decision(REGRA, "rule")),
        ("OUTRA", "Groceries", Decision(USUARIO, "map")),
        ("OUTRA", "Travel", Decision(GLOBAL, "map")),
        ("OUTRA", "Desconhecida", Decision(OUTROS, "default")),
        ("", None, Decision(OUTROS, "default")),  # sem estabelecimento, nenhuma regra casa
    ],
)
@pytest.mark.parametrize("source", [None, "map", "rule", "default"])
def test_ordem_de_decisao(
    source: Source | None, merchant: str, provider: str | None, esperado: Decision
) -> None:
    assert _decide(CategoryState(ATUAL, source), merchant, provider) == esperado


def test_categoria_do_banco_sem_diferenca_de_caixa() -> None:
    sem_escolha = CategoryState(None, None)

    def decidida(do_usuario: dict[str, UUID], do_app: dict[str, UUID]) -> Decision:
        nome = "Loans and financing"
        return decide(sem_escolha, "LOJA", nome, {}, do_usuario, do_app, ATUAL)

    outra_caixa = "Loans and Financing"
    a, b = UUID(int=71), UUID(int=72)
    assert decidida({}, {outra_caixa: a}) == Decision(a, "map")
    assert decidida({outra_caixa: b}, {"Loans and financing": a}) == Decision(b, "map")
    assert decidida({}, {outra_caixa: a, "Loans and financing": b}) == Decision(b, "map")
    assert decidida({}, {"Loans": a}) == Decision(ATUAL, "default")


@dataclass
class Tx:
    id: UUID
    category_source: Source | None
    date: date
    competence_month: date | None = None
    merchant_norm: str | None = "LOJA"


def test_reaplica_so_nao_editadas_do_mes_corrente_em_diante() -> None:
    fontes: list[Source | None] = [None, "map", "rule", "default", "user", "installment"]
    txs = [Tx(UUID(int=n), fonte, date(2026, 3, 1)) for n, fonte in enumerate(fontes)]
    txs += [
        Tx(UUID(int=10), "map", date(2026, 2, 28)),  # mês fechado
        Tx(UUID(int=11), "map", date(2026, 2, 20), date(2026, 3, 1)),  # fatura de março
        Tx(UUID(int=12), "map", date(2026, 3, 2), date(2026, 2, 1)),  # fatura de fevereiro
        Tx(UUID(int=13), "map", date(2027, 1, 5)),  # futura
        Tx(UUID(int=14), "map", date(2026, 3, 1), merchant_norm="OUTRA"),
    ]
    rule = rule_from_correction("LOJA", REGRA)
    assert rule == RuleUpsert("LOJA", REGRA)
    assert reapply(rule, txs, HOJE) == [UUID(int=n) for n in (0, 1, 2, 3, 11, 13)]


def test_regra_sem_estabelecimento_nao_reaplica() -> None:
    txs = [Tx(UUID(int=1), None, HOJE, merchant_norm="")]
    assert reapply(RuleUpsert("", REGRA), txs, HOJE) == []


def _yaml(nome: str) -> dict[str, Any]:
    dados = yaml.safe_load((CONFIG / nome).read_text(encoding="utf-8"))
    assert isinstance(dados, dict)
    return dados


def test_categorias_padrao() -> None:
    nomes = (
        "Mercado; Restaurante; Delivery; Transporte; Combustível; Moradia; "
        "Contas (luz/água/internet); Saúde; Educação; Lazer; Assinaturas; Compras; Viagem; "
        "Impostos e taxas; Pets; Presentes; Investimento (aporte); Salário; Outras receitas; "
        "Pix e transferências; Boletos; Financiamentos; Serviços; Outros"
    )
    padrao = _yaml("default_categories.yaml")
    assert "; ".join(padrao.values()) == nomes
    assert padrao["mercado"] == "Mercado"
    assert padrao["outros"] == "Outros"


def test_mapa_do_provedor_aponta_para_chaves_padrao() -> None:
    mapa = _yaml("provider_category_map.yaml")
    assert set(mapa.values()) <= set(_yaml("default_categories.yaml"))
    assert len(mapa) == 130  # toda a árvore publicada pela Pluggy e uma grafia da API (A-T40)
    assert len({p.casefold() for p in mapa}) == len(mapa)  # the case does not matter
    assert mapa["Accomodation"] == mapa["Accommodation"] == "viagem"
    assert mapa["Groceries"] == "mercado"
    assert mapa["Gas stations"] == "combustivel"
    assert mapa["Food delivery"] == "delivery"
    assert mapa["Credit card payment"] == "outros"
    assert mapa["Transfer - PIX"] == mapa["Same person transfer"] == "pix_transferencias"
    assert mapa["Transfer - Bank slip (Boleto)"] == mapa["Bank slip"] == "boletos"
    assert (mapa["Loans"], mapa["Real estate financing"]) == ("financiamentos", "moradia")
    assert mapa["Services"] == mapa["Insurance"] == "servicos"
    assert {p for p, chave in mapa.items() if chave == "outros"} == {
        "Credit card payment", "Debt card", "Legal obligations", "Blocked balances", "Alimony",
        "Donations",
    }  # fmt: skip
