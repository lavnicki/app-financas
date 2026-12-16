"""Escolha direta e compra parcelada (R7, R9, 0005): a compra fica com a edição direta mais
recente; a herdada guarda a automática anterior (`inherited_over_*`). Chave ambígua (mesmo
`installment_no` não nulo, ativas ou estornadas): nada se propaga."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection
from pydantic import BaseModel

from finapp.db.repos import categories
from finapp.db.repos import transactions as txs


class Reconciled(BaseModel):
    category_id: UUID | None  # a categoria aplicada à compra
    released: list[UUID]  # as parcelas que deixaram de ser `installment` nesta chamada


# `user` volta à própria escolha; `installment` à anterior, se ativa (senão fica sem nada).
_DESFAZ = (
    "update transactions t set"
    " category_id = case when t.category_source = 'user'"
    " then coalesce(t.user_category_id, t.category_id) else a.id end,"
    " category_source = case when t.category_source = 'user' then 'user'"
    " when a.id is not null then t.inherited_over_source end,"
    " inherited_over_category_id = null, inherited_over_source = null"
    " from transactions o left join categories a"
    " on a.id = o.inherited_over_category_id and a.archived_at is null"
    " where o.id = t.id and t.category_source in ('user', 'installment') and "
)


def _desfaz(conn: Connection[Any], where: str, params: tuple[Any, ...]) -> list[UUID]:
    rows = conn.execute(
        _DESFAZ + where + " returning t.id, t.category_source is distinct from 'user'", params
    ).fetchall()
    return [r[0] for r in rows if r[1]]


def _lock(conn: Connection[Any], purchase_key: str) -> bool:
    """Trava as parcelas e diz se a chave é ambígua (estornadas contam)."""
    nums = [
        r[0]
        for r in conn.execute(
            "select installment_no from transactions where purchase_key = %s"
            " order by id for update",
            (purchase_key,),
        ).fetchall()
        if r[0] is not None
    ]
    return len(nums) != len(set(nums))


def correct_category(conn: Connection[Any], tx_id: UUID, category_id: UUID) -> bool:
    """Edição direta (A-T18), com a trava do usuário antes de ler a chave. `False` se a transação
    não é do usuário; `LookupError` se a categoria não está ativa."""
    categories.lock_categorization(conn)
    row = conn.execute("select purchase_key from transactions where id = %s", (tx_id,)).fetchone()
    if row is None:
        return False
    if (
        conn.execute(
            "select 1 from categories where id = %s and archived_at is null for share",
            (category_id,),
        ).fetchone()
        is None
    ):
        raise LookupError("categoria inexistente ou arquivada")
    if row[0] is not None:
        _lock(conn, row[0])
    txs.set_category(conn, tx_id, category_id, "user")
    conn.execute(
        "update transactions set user_category_id = %s,"
        " user_category_seq = nextval('transactions_user_category_seq'),"
        " inherited_over_category_id = null, inherited_over_source = null where id = %s",
        (category_id, tx_id),
    )
    if row[0] is not None:
        reconcile_purchase(conn, row[0])
    return True


def reconcile_purchase(conn: Connection[Any], purchase_key: str) -> Reconciled:
    """Rodada (A-T13): com `user` ativa, as ativas ficam com a edição mais recente (as demais
    viram `installment`); sem ela, ou com chave ambígua, desfaz a herança."""
    if _lock(conn, purchase_key):
        return Reconciled(
            category_id=None, released=_desfaz(conn, "t.purchase_key = %s", (purchase_key,))
        )
    row = conn.execute(
        "select coalesce(user_category_id, category_id) from transactions"
        " where purchase_key = %s and category_source = 'user' and removed_at is null"
        " order by user_category_seq desc nulls last, id desc limit 1",
        (purchase_key,),
    ).fetchone()
    if row is None:
        where = "t.purchase_key = %s and t.category_source = 'installment'"
        return Reconciled(category_id=None, released=_desfaz(conn, where, (purchase_key,)))
    conn.execute(  # `user` editada antes da 0005: guarda a vigente, sem avançar a ordem
        "update transactions set user_category_id = coalesce(user_category_id, category_id),"
        " category_id = %s"
        " where purchase_key = %s and category_source = 'user' and removed_at is null",
        (row[0], purchase_key),
    )
    conn.execute(  # guarda a categoria automática só na 1ª herança
        "update transactions set"
        " inherited_over_category_id = case when category_source = 'installment'"
        " then inherited_over_category_id else category_id end,"
        " inherited_over_source = case when category_source = 'installment'"
        " then inherited_over_source else category_source end,"
        " category_id = %s, category_source = 'installment'"
        " where purchase_key = %s and category_source is distinct from 'user'"
        " and removed_at is null",
        (row[0], purchase_key),
    )
    return Reconciled(category_id=row[0], released=[])


def detach_from_purchase(conn: Connection[Any], tx_id: UUID) -> bool:
    """A transação sai da compra. `True` se deixou de ser `installment`."""
    conn.execute("select 1 from transactions where id = %s for update", (tx_id,))
    return bool(_desfaz(conn, "t.id = %s", (tx_id,)))
