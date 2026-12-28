"""Parcelas a pagar (A-T34a; R12): calendário por fatura, sem depender da `date`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from itertools import permutations

import pytest

from finapp.rules.commitments import (
    Bill,
    Commitment,
    NextBill,
    Parcel,
    add_months,
    bill_amount,
    bill_months,
    by_month,
    commitments,
    next_bill,
    purchases,
)

NOV, DEZ, JAN, FEV = date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)
HOJE = date(2026, 12, 23)


def p(no: int, dia: date, due: date | None = None, total: int = 10, valor: str = "100") -> Parcel:
    return Parcel("LOJA", dia, D(valor), no, total, due)


def _c(no: int, mes: date, total: int = 10, valor: str = "100") -> Commitment:
    return Commitment("LOJA", D(valor), no, total, mes)


@pytest.mark.parametrize(
    ("vencimentos", "esperado"),
    [
        ([date(2026, 12, 10), date(2027, 1, 10)], (JAN, FEV)),  # a de janeiro já fechou
        ([date(2026, 12, 23)], (DEZ, JAN)),  # vence hoje
        ([date(2026, 11, 10), date(2026, 12, 10)], (JAN, JAN)),  # repete o dia 10
        ([date(2026, 11, 28)], (DEZ, DEZ)),  # o dia 28 ainda não chegou
        ([], (JAN, JAN)),
    ],
)
def test_meses_da_proxima_fatura(vencimentos: list[date], esperado: tuple[date, date]) -> None:
    assert bill_months(vencimentos, HOJE) == esperado


def test_vencimento_no_dia_31_num_mes_curto() -> None:
    assert bill_months([date(2027, 1, 31)], date(2027, 2, 28)) == (FEV, FEV)


def test_parcela_na_proxima_fatura_conta_e_na_vencida_nao() -> None:
    [c] = commitments([p(3, date(2026, 12, 5), date(2027, 1, 10))], JAN, FEV)
    assert (c, c.left, c.due) == (_c(3, JAN), 8, D(800))
    assert c.last_month == date(2027, 8, 1)
    [c] = commitments([p(3, date(2026, 11, 5), date(2026, 12, 10))], JAN, JAN)
    assert (c, c.left) == (_c(4, JAN), 7)


@pytest.mark.parametrize("repetida", [True, False])
def test_futuras_listadas_pelo_banco_nao_mudam_o_resultado(repetida: bool) -> None:
    compra = date(2026, 9, 20)
    datas = [compra if repetida else add_months(compra, n - 1).replace(day=20) for n in range(11)]
    lista = [p(3, datas[3], date(2026, 12, 10))] + [p(n, datas[n]) for n in range(4, 11)]
    assert commitments(lista, JAN, JAN) == [_c(4, JAN)]
    assert commitments(lista[:1], JAN, JAN) == [_c(4, JAN)]


def test_compra_nova_sem_fatura_comeca_na_fatura_aberta() -> None:
    assert commitments([p(1, HOJE, total=3)], JAN, FEV) == [_c(1, FEV, total=3)]


def test_terminada_e_parada_ficam_fora() -> None:
    terminada = p(10, date(2026, 11, 5), date(2026, 12, 10))
    parada = p(2, date(2026, 9, 5), date(2026, 11, 10))  # a 3ª já deveria estar em dezembro
    assert commitments([terminada], JAN, JAN) == commitments([parada], JAN, JAN) == []
    futura = p(10, date(2027, 5, 5))  # listada ou não, a compra parada fica fora
    assert commitments([parada, futura], JAN, JAN) == []


def test_centavos_numa_parcela_nao_duplicam_a_compra() -> None:
    lista = [
        p(1, date(2026, 11, 5), date(2026, 12, 10), total=3, valor="33.34"),
        p(2, date(2026, 12, 5), total=3, valor="33.33"),
    ]
    assert commitments(lista, JAN, JAN) == [_c(2, JAN, total=3, valor="33.34")]


def test_valor_projetado_nao_depende_das_pendentes_listadas() -> None:
    lancada = p(3, date(2026, 11, 5), date(2026, 12, 10))
    pendente = p(4, date(2026, 12, 5), valor="99.99")
    so_ela, com_pendente = ([lancada], [lancada, pendente])
    [c] = commitments(com_pendente, JAN, JAN)
    assert commitments(so_ela, JAN, JAN) == [c]
    assert (c.due, by_month([c])[JAN]) == (D(700), D(100))


def test_compras_iguais_no_mesmo_dia_contam_duas_vezes() -> None:
    due = date(2026, 12, 10)
    lista = [p(1, date(2026, 11, 5), due)] * 2 + [p(2, date(2026, 12, 5))] * 2
    assert commitments(lista, JAN, JAN) == [_c(2, JAN)] * 2


def test_compras_parecidas_nao_criam_uma_terceira() -> None:
    dia, due = date(2026, 11, 5), date(2026, 12, 10)
    lancadas = [p(1, dia, due), p(1, dia, due, valor="100.10")]
    # A de 100,10 cabe nas duas compras; a de 99,99, só na de 100,00.
    pendentes = [p(2, date(2026, 12, 5), valor="100.10"), p(2, date(2026, 12, 6), valor="99.99")]
    so_elas = commitments(lancadas, JAN, JAN)
    assert sum(c.due for c in so_elas) == D("1800.90")
    assert commitments(lancadas + pendentes, JAN, JAN) == so_elas
    pendentes = [p(2, date(2026, 12, 5), valor="100.05"), p(2, date(2026, 12, 6), valor="99.95")]
    assert commitments(lancadas + pendentes, JAN, JAN) == so_elas  # a 2ª muda a 1ª de compra


def test_parcela_seguinte_nao_depende_de_onde_a_anterior_entrou() -> None:
    dia, due = date(2026, 11, 5), date(2026, 12, 10)
    lancadas = [p(1, dia, due), p(1, dia, due, valor="100.10")]
    # A 2ª cabe nas duas compras; a 3ª, só na de 100,00.
    pendentes = [p(2, date(2026, 12, 5), valor="100.04"), p(3, date(2027, 1, 5), valor="99.91")]
    so_elas = commitments(lancadas, JAN, JAN)
    assert commitments(lancadas + pendentes, JAN, JAN) == so_elas
    assert (sum(c.due for c in so_elas), by_month(so_elas)[JAN]) == (D("1800.90"), D("200.10"))


@pytest.mark.parametrize("repetida", [True, False])
@pytest.mark.parametrize("pendentes", [True, False])
def test_compras_iguais_em_faturas_diferentes_nao_se_misturam(
    repetida: bool, pendentes: bool
) -> None:
    """Mesma loja, valor e mês; uma antes e a outra depois do fechamento."""

    def compra(dia: int, primeira: date, lancadas: int) -> list[Parcel]:
        datas = [add_months(NOV, 0 if repetida else n).replace(day=dia) for n in range(10)]
        dues = [add_months(primeira, n).replace(day=10) for n in range(lancadas)]
        dues_ou_nada = dues + [None] * (10 - lancadas if pendentes else 0)
        return [p(n + 1, datas[n], due) for n, due in enumerate(dues_ou_nada)]

    mar = date(2027, 3, 1)
    a, b = compra(5, DEZ, 3), compra(20, JAN, 2)
    juntas = commitments(a + b, mar, mar)
    assert juntas == commitments(b, mar, mar) + commitments(a, mar, mar)  # a que termina depois
    assert [(c.next_no, c.due) for c in juntas] == [(3, D(800)), (4, D(700))]
    assert commitments(b + a, mar, mar) == juntas


def test_compras_de_meses_ou_valores_diferentes_nao_se_juntam() -> None:
    a, b = p(1, date(2026, 11, 5), date(2026, 12, 10)), p(3, date(2026, 11, 6), date(2026, 12, 10))
    caro = p(2, date(2026, 12, 5), valor="250")
    achadas = commitments([a, b, caro], JAN, JAN)
    assert {(c.next_no, c.amount) for c in achadas} == {(2, D(100)), (4, D(100)), (2, D(250))}


def _real(compra: date, primeira: date, em_fatura: int, total: int = 6) -> list[Parcel]:
    """Real calendar: the 2nd in the month of the 1st; the pending ones skip a month."""
    meses = [0, *range(total - 1)]
    meses[em_fatura:] = range(em_fatura, total)
    datas = [add_months(compra, m).replace(day=compra.day) for m in meses]
    dues = [add_months(primeira, n).replace(day=10) for n in range(em_fatura)]
    faturas = dues + [None] * (total - em_fatura)
    return [p(n + 1, datas[n], due, total) for n, due in enumerate(faturas)]


@pytest.mark.parametrize("em_fatura", [1, 2, 3, 4])
def test_datas_do_banco_nao_dividem_a_compra(em_fatura: int) -> None:
    lista = _real(date(2026, 10, 28), add_months(JAN, 1 - em_fatura), em_fatura)
    assert purchases(lista) == [lista]
    assert commitments(lista, JAN, FEV) == [_c(em_fatura, JAN, total=6)]


def test_duas_parcelas_na_mesma_fatura_sao_da_mesma_compra() -> None:
    due = date(2027, 1, 10)
    lista = [p(1, date(2026, 11, 5), date(2026, 12, 10)), p(2, date(2026, 12, 5), due)]
    lista += [p(3, date(2026, 12, 5), due), p(4, date(2027, 1, 5), date(2027, 2, 10))]
    assert purchases(lista) == [lista]


@pytest.mark.parametrize("desde", [0, 1, 2])
@pytest.mark.parametrize(("a_em", "b_em"), [(3, 2), (4, 3), (6, 5), (2, 1)])
def test_compras_iguais_em_meses_seguidos_nao_trocam_parcelas(
    a_em: int, b_em: int, desde: int
) -> None:
    a = _real(date(2026, 10, 28), date(2026, 11, 1), a_em)[desde:]
    b = _real(date(2026, 11, 28), date(2026, 12, 1), b_em)[desde:]
    for lista in (a + b, b + a, (a + b)[::-1]):
        assert sorted(purchases(lista), key=lambda g: g[0].day) == [a, b]


def test_pendente_que_pula_um_mes_volta_para_a_sua_compra() -> None:
    def compra(mes: date, dia: int) -> list[Parcel]:  # billed 1 and 2; pending 3 skips a month
        datas = [add_months(mes, n).replace(day=dia) for n in (0, 1, 3)]
        dues = [add_months(mes, n).replace(day=10) for n in (1, 2)]
        return [p(n + 1, datas[n], due, 5) for n, due in enumerate([*dues, None])]

    a, b = compra(NOV, 5), compra(DEZ, 20)
    for ordem in permutations(a + b):
        assert sorted(purchases(ordem), key=lambda g: g[0].day) == [a, b]


NOV10, DEZ10, JAN10, FEV10 = (add_months(NOV, n).replace(day=10) for n in range(4))


@pytest.mark.parametrize(
    "compras",
    [
        # The bill comes before the date, and the date before the slack of one month.
        [
            [
                p(1, date(2026, 11, 5), DEZ10),
                p(2, date(2026, 12, 28), JAN10),
                p(3, date(2027, 2, 5)),
            ],
            [p(2, date(2026, 10, 5), DEZ10), p(3, date(2026, 12, 5))],
        ],
        [
            [p(2, date(2026, 11, 5), DEZ10), p(3, date(2027, 1, 28))],
            [
                p(1, date(2026, 11, 5), DEZ10),
                p(2, date(2026, 11, 28), JAN10),
                p(3, date(2027, 1, 5)),
            ],
        ],
        # What the bill placed does not leave to make room for a weaker link.
        [
            [p(1, date(2026, 10, 28), NOV10), p(2, date(2026, 10, 28), DEZ10)],
            [p(1, date(2026, 11, 28), DEZ10)],
            [p(2, date(2026, 9, 28), NOV10)],
        ],
        # Posted late: the bills are one month apart and the dates are not.
        [[p(1, date(2026, 11, 5), DEZ10), p(2, date(2027, 2, 2), FEV10)]],
        # The bank repeats the date and the history lacks the ones in between.
        [[p(1, date(2026, 11, 5), DEZ10), p(4, date(2026, 11, 5))]],
    ],
)
def test_a_fatura_vale_mais_que_a_data_e_a_data_mais_que_a_folga(
    compras: list[list[Parcel]],
) -> None:
    for ordem in permutations([x for c in compras for x in c]):
        achadas = purchases(ordem)
        assert len(achadas) == len(compras)
        assert all(c in achadas for c in compras)


def test_a_ordem_da_lista_nao_muda_as_compras() -> None:
    dia = date(2026, 9, 5)
    lista = [p(1, dia, date(2026, 9, 10)), p(1, dia, date(2026, 10, 10)), p(2, dia)]
    assert all(purchases(o) == purchases(lista) for o in permutations(lista))


def test_compras_iguais_no_mesmo_dia_com_o_calendario_real() -> None:
    a = _real(date(2026, 10, 28), date(2026, 11, 1), 3, total=3)
    for ordem in permutations(a + a):
        assert purchases(ordem) == [a, a]


def test_soma_por_mes_na_virada_do_ano_sem_pular_mes() -> None:
    compras = [_c(9, NOV), _c(1, FEV, total=1, valor="30")]
    assert by_month(compras) == {NOV: D(100), DEZ: D(100), JAN: D(0), FEV: D(30)}
    assert by_month([]) == {}


DEZ24 = date(2026, 12, 24)


def _f(due: date, total: str | None = "300", close: date | None = None) -> Bill:
    return Bill(due, close, None if total is None else D(total))


@pytest.mark.parametrize(
    ("bills", "pagos", "esperada"),
    [
        ([], [], (JAN, None, None)),
        ([_f(DEZ10)], [], (JAN, None, None)),  # a de janeiro ainda não foi listada
        ([_f(JAN10)], [], (JAN, JAN10, D(300))),
        ([_f(JAN10, close=DEZ10)], [(HOJE, "100")], (JAN, JAN10, D(200))),  # parcial
        ([_f(JAN10, close=DEZ10)], [(DEZ24, "300")], (JAN, JAN10, D(300))),  # data futura
        ([_f(JAN10)], [(HOJE, "300")], (JAN, JAN10, D(300))),  # antes da janela
        ([_f(JAN10, close=DEZ10)], [(HOJE, "300")], (FEV, None, None)),
        (
            [_f(FEV10, "80"), _f(JAN10, close=DEZ10)],
            [(HOJE, "300")],
            (FEV, FEV10, D(80)),
        ),  # paga: a seguinte
        # Mesmo valor: o pagamento atrasado da vencida não quita a próxima.
        ([_f(DEZ10), _f(JAN10)], [(HOJE, "300")], (JAN, JAN10, D(300))),
        ([_f(DEZ10, "-100"), _f(JAN10)], [], (JAN, JAN10, D(300))),  # total credor não é pagamento
        # Sem total, fica em aberto e o crédito não passa para a seguinte.
        ([_f(JAN10, None, DEZ10), _f(FEV10)], [(HOJE, "300")], (JAN, JAN10, None)),
        ([_f(DEZ10, None), _f(JAN10)], [(DEZ10, "300")], (JAN, JAN10, D(300))),
    ],
)
def test_proxima_fatura_em_aberto(
    bills: list[Bill],
    pagos: list[tuple[date, str]],
    esperada: tuple[date, date | None, D | None],
) -> None:
    n = next_bill(bills, [(d, D(v)) for d, v in pagos], HOJE)
    assert (n.month, n.due, n.rest) == esperada


def test_valor_da_proxima_fatura() -> None:
    compras = [_c(4, JAN)]  # 100 em janeiro e 600 depois
    listada, falta = NextBill(JAN, FEV, JAN10, D(3200)), NextBill(JAN, JAN, None, None)
    assert bill_amount(D(14000), listada, compras) == (D(3200), False)
    assert bill_amount(D(900), listada, compras) == (D(900), False)  # nunca passa da dívida
    assert bill_amount(D(1000), falta, compras) == (D(400), True)
    assert bill_amount(D(500), falta, compras) == (D(500), True)  # o banco não inclui as futuras
    assert bill_amount(D(-100), listada, compras) == (D(0), False)
