"""Derivados e categoria da rodada (A-T13b, passo 4; R7, R9, ADR-05, ADR-07). Origens `user` e
`installment` nunca mudam aqui, e a marcação interna não é tocada."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import UUID

from finapp.db.repos import transactions
from finapp.db.repos.accounts import AccountKind, Bill
from finapp.db.repos.transactions import Transaction
from finapp.rules.categorize import PROTECTED, CategoryState, decide
from finapp.rules.installments import competence_month, purchase_key
from finapp.sync import seed


def _key(tx: Transaction, norm: str | None) -> str | None:
    no, total = tx.installment_no, tx.installment_total
    if no is None or total is None or not 1 <= no <= total:
        return None
    return purchase_key(str(tx.account_id), norm or "", tx.amount, total, no, tx.date)


class Deriver:
    """Uma por conexão da rodada; relê a configuração (`seed.load`) se a categoria some."""

    def __init__(self, conn: Any, today: date) -> None:
        self.conn, self.month, self.seed = conn, today.replace(day=1), seed.load(conn)

    def transaction(self, tx_id: UUID, kind: AccountKind, due: date | None, updated: bool) -> None:
        """Decide a sem categoria e a automática `updated` ou com competência nova, do mês corrente
        em diante; fora disso, a categoria gravada fica (o histórico não muda)."""
        tx = transactions.get_transaction(self.conn, tx_id)
        assert tx is not None
        norm = seed.normalize(tx.description)
        tipo: Literal["checking", "credit_card"] = (
            "credit_card" if kind == "credit_card" else "checking"
        )
        comp = competence_month(tipo, tx.date, due, None)
        transactions.set_derived(self.conn, tx.id, norm, comp, _key(tx, norm))
        if tx.category_source in PROTECTED:
            return
        mudou = updated or comp != tx.competence_month
        if tx.category_source is None or (mudou and comp >= self.month):
            try:
                self._grava(tx, norm)
            except LookupError:  # junção ou arquivamento depois da leitura: relê e decide de novo
                self.seed = seed.load(self.conn)
                self._grava(tx, norm)

    def bill(self, kind: AccountKind, antes: Bill | None, b: Bill) -> None:
        """Datas novas (inclusive a 1ª chegada da reservada): refaz as vinculadas, mesmo fora da
        janela."""
        if antes is not None and (antes.close_date, antes.due_date) != (b.close_date, b.due_date):
            for tx in transactions.list_by_bill(self.conn, b.account_id, b.id):
                self.transaction(tx.id, kind, b.due_date, updated=False)

    def _grava(self, tx: Transaction, norm: str | None) -> None:
        s, atual = self.seed, CategoryState(tx.category_id, tx.category_source)
        args = (s.rules, s.user_map, s.global_map, s.fallback)
        d = decide(atual, norm or "", tx.provider_category, *args)
        if (d.category_id, d.source) != (atual.category_id, atual.source):
            transactions.set_category(self.conn, tx.id, d.category_id, d.source)
