"""Escolha direta da categoria e compra parcelada (R7, R9), sobre a 0005.

`correct_category` (A-T18) e `reconcile_purchase` (A-T13) travam as parcelas da `purchase_key`
(`for update`, em ordem de id) antes de ler, e a correção trava antes a categoria (`for share`,
como `transactions.set_category`): correção, importação e junção da mesma compra se
serializam, sem ciclo de espera. Cada edição direta guarda a sua escolha (`user_category_id`) e a
sua ordem (`user_category_seq`); a categoria vigente da compra é a da edição mais recente.

Chave ambígua (duas transações ativas com o mesmo número de parcela, não nulo: compras distintas
que a A-T10 não separa): nada se propaga; cada edição direta volta à sua escolha e as herdadas
ficam sem categoria, para a rodada decidir de novo."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection

from finapp.db.repos import transactions as txs


def _lock(conn: Connection[Any], purchase_key: str) -> bool:
    """Trava as parcelas e diz se a chave é ambígua."""
    nums = [
        r[0]
        for r in conn.execute(
            "select installment_no, removed_at from transactions where purchase_key = %s"
            " order by id for update",
            (purchase_key,),
        ).fetchall()
        if r[0] is not None and r[1] is None
    ]
    return len(nums) != len(set(nums))


def correct_category(conn: Connection[Any], tx_id: UUID, category_id: UUID) -> bool:
    """Edição direta (A-T18): a transação fica `user` com a categoria, guarda a escolha com a
    próxima ordem e a compra dela é reconciliada. `False` se a transação não é do usuário;
    `LookupError` se a categoria não está ativa."""
    if (
        conn.execute(
            "select 1 from categories where id = %s and archived_at is null for share",
            (category_id,),
        ).fetchone()
        is None
    ):
        raise LookupError("categoria inexistente ou arquivada")
    row = conn.execute("select purchase_key from transactions where id = %s", (tx_id,)).fetchone()
    if row is None:
        return False
    if row[0] is not None:
        _lock(conn, row[0])
    txs.set_category(conn, tx_id, category_id, "user")
    conn.execute(
        "update transactions set user_category_id = %s,"
        " user_category_seq = nextval('transactions_user_category_seq') where id = %s",
        (category_id, tx_id),
    )
    if row[0] is not None:
        reconcile_purchase(conn, row[0])
    return True


def reconcile_purchase(conn: Connection[Any], purchase_key: str) -> UUID | None:
    """Rodada (A-T13), para cada compra que ganha, perde ou reativa uma parcela (a chave nova e
    a anterior): se alguma parcela ativa é `user`,
    a compra inteira fica com a escolha mais recente (as `user` continuam `user`, as demais viram
    `installment`) e devolve essa categoria; sem escolha do usuário ou com chave ambígua, `None`.
    Não avança a ordem."""
    if _lock(conn, purchase_key):
        conn.execute(
            "update transactions set"
            " category_id = case when category_source = 'user'"
            " then coalesce(user_category_id, category_id) end,"
            " category_source = case when category_source = 'user' then 'user' end"
            " where purchase_key = %s and category_source in ('user', 'installment')",
            (purchase_key,),
        )
        return None
    row = conn.execute(
        "select coalesce(user_category_id, category_id) from transactions"
        " where purchase_key = %s and category_source = 'user' and removed_at is null"
        " order by user_category_seq desc nulls last, id limit 1",
        (purchase_key,),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "update transactions set category_id = %s, category_source = case"
        " when category_source = 'user' then 'user' else 'installment' end"
        " where purchase_key = %s",
        (row[0], purchase_key),
    )
    return UUID(str(row[0]))
