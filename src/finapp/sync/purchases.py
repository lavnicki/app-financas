"""Compras parceladas na rodada (A-T13c; R7, R9, ADR-07). Compara o estado de cada transação antes
das gravações da conta e depois de todas elas; só então desvincula e reconcilia as chaves afetadas,
para que a ordem do lote não mude o resultado. Quem escolhe a categoria é o repositório."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from finapp.db.repos import purchases, transactions
from finapp.db.repos.transactions import Transaction

State = tuple[str | None, int | None, datetime | None]  # purchase_key, installment_no, removed_at


def state(tx: Transaction | None) -> State:
    return (None, None, None) if tx is None else (tx.purchase_key, tx.installment_no, tx.removed_at)


class Purchases:
    """Uma por `Deriver` (conexão); `flush` uma vez por conta, depois das gravações dela."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.antes: dict[UUID, State] = {}
        self.comp: dict[UUID, date] = {}  # competência efetiva anterior (#222)

    def note(self, tx_id: UUID, antes: Transaction | None) -> None:
        """Estado lido antes de `upsert_transaction`/`mark_removed`/`set_derived` (`None`: nova);
        vale a 1ª leitura da rodada da conta."""
        self.antes.setdefault(tx_id, state(antes))
        if antes is not None:  # nula: o mês da data anterior à gravação (A-T13b2)
            self.comp.setdefault(tx_id, antes.competence_month or antes.date.replace(day=1))

    def flush(self) -> set[UUID]:
        """Desvincula as que saíram da chave anterior e reconcilia cada chave (anterior e nova) uma
        vez, sobre o grupo final. Devolve as liberadas da herança."""
        chaves: set[str] = set()
        liberadas: set[UUID] = set()
        for tx_id, antes in self.antes.items():
            depois = state(transactions.get_transaction(self.conn, tx_id))
            if depois == antes:
                continue
            chaves.update(k for k in (antes[0], depois[0]) if k is not None)
            saiu = depois[0] != antes[0] or depois[2] is not None
            if antes[0] is not None and saiu and purchases.detach_from_purchase(self.conn, tx_id):
                liberadas.add(tx_id)
        for chave in sorted(chaves):
            liberadas.update(purchases.reconcile_purchase(self.conn, chave).released)
        self.antes.clear()
        self.comp.clear()
        return liberadas
