"""Forma dos dados do provedor, sem nenhum valor (A-T8, RK2). Puro, exceto `collect`, que lê."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Iterable
from typing import Any, Protocol

# Uma chave fora desta lista pode ser um dado (id, nome) usado como chave, então não é gravada.
# Fonte: OpenAPI pública da Pluggy (api.pluggy.ai/oas3.json, 2026-12-24), contas, transações,
# faturas e empréstimos.
CAMPOS = frozenset(
    """
    CET accountId accountNumber additionalCards additionalInfo allowsInstallments
    amortizationScheduled amortizationScheduledAdditionalInfo amount amountInAccountCurrency
    authenticationCode automaticallyInvestedBalance availableAmount availableAmountCurrencyCode
    availableAmounts availableCreditLimit balance balanceCloseDate balanceDueDate
    balanceForeignCurrency balloonPayments bankData barcode baseAmount billClosingDate
    billForecastDate billId billPostDate boletoMetadata branchNumber brand brandAdditionalInfo
    businessName calculation cardNumber category categoryId charge chargeType charges
    closingBalance cnae cnpj cnpjConsignee code consolidationType contractAmount contractDate
    contractNumber contractOutstandingBalance contractRemainingNumber contractedFees
    contractedFinanceCharges createdAt creditCardMetadata creditData creditLimit
    creditLineLimitType currencyCode customizedLimitAmount customizedLimitAmountCurrencyCode
    date description descriptionRaw digitableLine disaggregatedCreditLimits disbursementDates
    discountAmount documentNumber dueDate dueInstallments feeType feeTypeAdditionalInfo fees
    financeCharges firstInstallmentDueDate hasReservedBalance holderType id identification
    identificationNumber indexer indexerAdditionalInfo installmentId installmentNumber
    installmentPeriodicity installmentPeriodicityAdditionalInfo installments interestAmount
    interestRateType interestRates ipocCode isLimitFlexible isOverParcelPayment itemId kind
    level limitAmount limitAmountCurrencyCode limitAmountReason lineName lineNameAdditionalInfo
    marketingName merchant minimumPayment minimumPaymentAmount name number operationType
    operationTypeAdditionalInfo order otherCreditsAdditionalInfo otherCreditsType overParcel
    overdraftContractedLimit overdraftUsedLimit owner paidAmount paidDate paidInstallments
    pastDueInstallments payeeMCC payer paymentData paymentDate paymentMethod paymentMode
    paymentType payments penaltyAmount postFixedIndexerPercentage postFixedRate preFixedRate
    productName providerCode providerId purchaseDate rate ratePeriodicity rateType reason
    receiver receiverReferenceId referenceNumber referentialRateIndexerAdditionalInfo
    referentialRateIndexerSubType referentialRateIndexerType releases remuneration
    reservedBalances routingNumber routingNumberISPB settlementDate status subtype taxNumber
    taxPeriodicity taxType totalAmount totalAmountCurrencyCode totalInstallments
    totalNumberOfInstallments transactionDateTime transferNumber type typeContractRemaining
    typeNumberOfInstallments unarrangedOverdraftAmount updatedAt usedAmount
    usedAmountCurrencyCode value valueType warranties
    """.split()  # noqa: SIM905 (lista longa, sem aspas para ler melhor)
)
CHAVE_OMITIDA, UM_DE = "<chave fora da lista>", "<um de>"
type Registro = dict[str, Any]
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
    formas = [g for f in formas for g in (f[UM_DE] if isinstance(f, dict) and UM_DE in f else [f])]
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
    return unidas[0] if len(unidas) == 1 else {UM_DE: unidas}


def shape(obj: object) -> Any:
    """Troca todo valor pelo nome do tipo. Uma lista vira um elemento com a união dos seus itens."""
    if isinstance(obj, dict):
        campos: dict[str, list[Any]] = {}
        for chave, valor in obj.items():
            nome = chave if chave in CAMPOS else CHAVE_OMITIDA
            campos.setdefault(nome, []).append(shape(valor))
        return {nome: _unir(formas) for nome, formas in campos.items()}
    if isinstance(obj, list):
        return [_unir([shape(item) for item in obj])] if obj else []
    if isinstance(obj, str):
        return _texto(obj)
    return _TIPOS.get(type(obj), "outro")


class RawReader(Protocol):
    """Leitura sem normalizar: o dump existe para ver o que o mapeamento não espera (RK2)."""

    def raw_accounts(self, item_id: str) -> list[Registro]: ...

    def raw_transactions(self, account_id: str, since: dt.date) -> list[Registro]: ...

    def raw_bills(self, account_id: str) -> list[Registro]: ...

    def raw_loans(self, item_id: str) -> list[Registro]: ...


def collect(
    reader: RawReader,
    item_ids: Iterable[str],
    since: dt.date,
    on_read: Callable[[str], None] = lambda nome: None,
) -> dict[str, list[Registro]]:
    """Registros brutos por endpoint. Contêm dados reais: servem só de entrada para `shape`.

    `on_read` receives the fixed name of each reading before it starts, to name the one that fails.
    """
    nomes = ("accounts", "transactions_checking", "transactions_card", "bills", "loans")
    brutos: dict[str, list[Registro]] = {nome: [] for nome in nomes}
    for item_id in item_ids:
        on_read("accounts")
        contas = reader.raw_accounts(item_id)
        brutos["accounts"] += contas
        for conta in contas:
            conta_id, tipo = conta.get("id"), conta.get("type")
            if not isinstance(conta_id, str) or tipo not in ("BANK", "CREDIT"):
                continue  # outro tipo de conta não tem fixture para comparar
            destino = "transactions_card" if tipo == "CREDIT" else "transactions_checking"
            on_read(destino)
            brutos[destino] += reader.raw_transactions(conta_id, since)
            if tipo == "CREDIT":
                on_read("bills")
                brutos["bills"] += reader.raw_bills(conta_id)
        on_read("loans")
        brutos["loans"] += reader.raw_loans(item_id)
    return brutos
