"""Derivados e categoria da rodada (A-T13b, passo 4; R7, R9, ADR-05, ADR-07). Origens `user` e
`installment` nunca mudam aqui, e a marcação interna não é tocada."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from finapp.db.repos import transactions
from finapp.db.repos.accounts import Bill
from finapp.db.repos.transactions import Transaction
from finapp.rules.categorize import PROTECTED, CategoryState, decide
from finapp.rules.installments import competence_month, expected_due, purchase_key
from finapp.sync import seed
from finapp.sync.purchases import Purchases


def _key(tx: Transaction, norm: str | None) -> str | None:
    no, total = tx.installment_no, tx.installment_total
    if no is None or total is None or not 1 <= no <= total:
        return None
    return purchase_key(str(tx.account_id), norm or "", tx.amount, total, no, tx.date)


class Deriver:
    """Uma por conexão da rodada; relê a configuração (`seed.load`) se a categoria some."""

    def __init__(self, conn: Any, today: date) -> None:
        self.conn, self.month, self.seed = conn, today.replace(day=1), seed.load(conn)
        self.pend: dict[UUID, tuple[bool, date]] = {}  # (updated, competência efetiva anterior)
        self.compras = Purchases(conn)  # A-T13c: o estado anterior das parcelas

    def transaction(self, tx_id: UUID, due: date | None, updated: bool) -> None:
        """Grava os derivados; a categoria só é decidida em `flush`, com a competência final."""
        tx = transactions.get_transaction(self.conn, tx_id)
        assert tx is not None
        norm = seed.normalize(tx.description)
        comp = competence_month("credit_card" if due else "checking", tx.date, due, None)
        transactions.set_derived(self.conn, tx.id, norm, comp, _key(tx, norm))
        efetiva = self.compras.comp.get(tx.id, tx.competence_month or tx.date.replace(day=1))
        antes = self.pend.get(tx.id, (False, efetiva))
        self.pend[tx.id] = (antes[0] or updated, antes[1])

    def flush(self) -> None:
        """Depois das faturas da conta, fora as protegidas: decide a sem categoria (qualquer mês) e
        a `updated` ou com competência nova, do mês corrente em diante; senão a categoria fica."""
        for tx_id, (updated, anterior) in self.pend.items():
            tx = transactions.get_transaction(self.conn, tx_id)
            assert tx is not None
            comp, origem = tx.competence_month, tx.category_source
            mudou = (updated or comp != anterior) and comp is not None and comp >= self.month
            if origem not in PROTECTED and (tx.category_id is None or mudou):
                self._decide(tx)
        self.pend.clear()
        for tx_id in self.compras.flush():  # liberadas: sem categoria ou do mês corrente em diante
            tx = transactions.get_transaction(self.conn, tx_id)
            assert tx is not None
            comp = tx.competence_month or tx.date.replace(day=1)
            if tx.removed_at is None and (tx.category_id is None or comp >= self.month):
                self._decide(tx)

    def bill(self, antes: Bill | None, b: Bill) -> None:
        """Datas novas (inclusive a 1ª chegada da reservada): refaz as vinculadas, mesmo fora da
        janela."""
        if antes is not None and (antes.close_date, antes.due_date) != (b.close_date, b.due_date):
            for tx in transactions.list_by_bill(self.conn, b.account_id, b.id):
                self.compras.note(tx.id, tx)
                self.transaction(tx.id, b.due_date, updated=False)

    def unbilled(self, account_id: UUID, bills: list[Bill]) -> None:
        """Card, after its bills: estimates the due date of what still has no bill (A-T35).

        `bills`: only those listed in this run; a bill the bank withdrew is not a reference."""
        ref = max(
            (b for b in bills if b.due_date), key=lambda b: b.due_date or date.min, default=None
        )
        for tx in transactions.list_unbilled(self.conn, account_id):
            due = tx.date  # without a reference, the month of the posting
            if ref is not None and ref.due_date is not None:
                due = expected_due(tx.date, ref.due_date, ref.close_date)
            if tx.competence_month != due.replace(day=1):
                self.compras.note(tx.id, tx)
                self.transaction(tx.id, due, updated=False)

    def _decide(self, tx: Transaction) -> None:
        try:
            self._grava(tx)
        except LookupError:  # junção ou arquivamento depois da leitura: relê e decide
            self.seed = seed.load(self.conn)
            self._grava(tx)

    def _grava(self, tx: Transaction) -> None:
        s, atual = self.seed, CategoryState(tx.category_id, tx.category_source)
        args = (s.rules, s.user_map, s.global_map, s.fallback)
        d = decide(atual, tx.merchant_norm or "", tx.provider_category, *args)
        if (d.category_id, d.source) != (atual.category_id, atual.source):
            transactions.set_category(self.conn, tx.id, d.category_id, d.source)
