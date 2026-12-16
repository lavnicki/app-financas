"""Provedor fictício sobre as fixtures no formato da Pluggy (G2, NF18). Sem rede."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from finapp.providers.base import (
    ProviderAccount,
    ProviderBill,
    ProviderItem,
    ProviderLoan,
    ProviderTransaction,
)
from finapp.providers.pluggy_mapping import (
    Json,
    to_account,
    to_bill,
    to_item,
    to_loan,
    to_transaction,
)


class FakeProvider:
    """Implementa `DataProvider`. As fixtures têm um item e um só cartão."""

    def __init__(self, fixtures_dir: Path) -> None:
        self._dir = fixtures_dir

    def _ler(self, nome: str) -> Json:
        conteudo: Json = json.loads((self._dir / nome).read_text(encoding="utf-8"))
        return conteudo

    def _resultados(self, nome: str) -> list[Json]:
        resultados: list[Json] = self._ler(nome)["results"]
        return resultados

    def get_item(self, item_id: str) -> ProviderItem:
        item = to_item(self._ler("item.json"))
        if item.id != item_id:
            raise LookupError("item inexistente")
        return item

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        contas = map(to_account, self._resultados("accounts.json"))
        return [c for c in contas if c.item_id == item_id]

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        nomes = ("transactions_checking.json", "transactions_card.json")
        txs = (to_transaction(r) for nome in nomes for r in self._resultados(nome))
        return [t for t in txs if t.account_id == account_id and t.date >= since]

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        # A fatura não diz a conta: com um só cartão nas fixtures, todas são dele.
        contas = map(to_account, self._resultados("accounts.json"))
        if not any(c.id == account_id and c.kind == "credit_card" for c in contas):
            return []
        return [to_bill(r, account_id) for r in self._resultados("bills.json")]

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        brutos = self._resultados("loans.json")
        return [to_loan(r) for r in brutos if r["itemId"] == item_id]

    def create_connect_token(self, client_user_id: str) -> str:
        return "fake-connect-token"

    def delete_item(self, item_id: str) -> None:
        """Nada a apagar: as fixtures são somente leitura."""
