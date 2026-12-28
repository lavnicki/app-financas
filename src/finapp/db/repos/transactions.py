"""Transações (R4, R7, R8, R9, NF8). Upsert pela chave do provedor (ADR-04).

O provedor só escreve os seus campos; os derivados (regras) e as escolhas do usuário têm
funções próprias, e uma escolha `user` nunca é sobrescrita por regra (R7, R8).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row
from pydantic import BaseModel

from finapp.db.repos import categories

Status = Literal["pending", "posted"]
# `installment`: herdada de outra parcela da compra (protegida, mas não é correção: M1).
CategorySource = Literal["map", "rule", "user", "default", "installment"]
InternalKind = Literal["bill_payment", "transfer"]
InternalSource = Literal["auto", "user"]


class TxIn(BaseModel):
    """Os campos que vêm do provedor."""

    provider_tx_id: str
    date: date
    amount: Decimal
    description: str | None
    provider_category: str | None
    status: Status
    bill_id: UUID | None = None
    installment_no: int | None = None
    installment_total: int | None = None


class Transaction(TxIn):
    id: UUID
    user_id: UUID
    account_id: UUID
    merchant_norm: str | None
    competence_month: date | None
    purchase_key: str | None
    category_id: UUID | None
    category_source: CategorySource | None
    internal_kind: InternalKind | None
    internal_source: InternalSource | None
    internal_pair_id: UUID | None
    removed_at: datetime | None


class Upserted(BaseModel):
    id: UUID
    outcome: Literal["inserted", "updated", "unchanged"]


_PROVIDER = (
    "date",
    "amount",
    "description",
    "provider_category",
    "status",
    "bill_id",
    "installment_no",
    "installment_total",
)


def upsert_transaction(conn: Connection[Any], account_id: UUID, tx: TxIn) -> Upserted:
    """Grava os campos do provedor e limpa `removed_at`. "unchanged" se nada mudou."""
    valores = [getattr(tx, c) for c in _PROVIDER]
    row = conn.execute(
        "insert into transactions (user_id, account_id, provider_tx_id, date, amount,"
        " description, provider_category, status, bill_id, installment_no, installment_total)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid,"
        " %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (account_id, provider_tx_id) do update set"
        " date = excluded.date, amount = excluded.amount, description = excluded.description,"
        " provider_category = excluded.provider_category, status = excluded.status,"
        " bill_id = excluded.bill_id, installment_no = excluded.installment_no,"
        " installment_total = excluded.installment_total, removed_at = null"
        " where (transactions.date, transactions.amount, transactions.description,"
        " transactions.provider_category, transactions.status, transactions.bill_id,"
        " transactions.installment_no, transactions.installment_total, transactions.removed_at)"
        " is distinct from (excluded.date, excluded.amount, excluded.description,"
        " excluded.provider_category, excluded.status, excluded.bill_id,"
        " excluded.installment_no, excluded.installment_total, null::timestamptz)"
        " returning id, xmax = 0",
        (account_id, tx.provider_tx_id, *valores),
    ).fetchone()
    if row is not None:
        return Upserted(id=row[0], outcome="inserted" if row[1] else "updated")
    atual = get_by_provider_id(conn, account_id, tx.provider_tx_id)
    if atual is None:  # a linha existe, mas é de outro usuário: o RLS esconde
        raise LookupError("transação não encontrada para o usuário da sessão")
    return Upserted(id=atual.id, outcome="unchanged")


def set_derived(
    conn: Connection[Any],
    tx_id: UUID,
    merchant_norm: str | None,
    competence_month: date | None,
    purchase_key: str | None,
) -> bool:
    cur = conn.execute(
        "update transactions set merchant_norm = %s, competence_month = %s, purchase_key = %s"
        " where id = %s",
        (merchant_norm, competence_month, purchase_key, tx_id),
    )
    return cur.rowcount == 1


def set_category(
    conn: Connection[Any], tx_id: UUID, category_id: UUID | None, source: CategorySource
) -> bool:
    """`False` se a transação não existe para o usuário ou se a origem nova não pode trocar a
    atual: `user` só cede a `user`; `installment` só a `user` ou `installment`. A categoria é
    travada (`for share`) e precisa estar ativa, senão `LookupError`: uma junção ou um
    arquivamento concorrente espera esta gravação ou a recusa. A correção da tela (A-T18) passa
    por `purchases.correct_category` (A-T3g), que registra a escolha e a propaga na compra."""
    if (
        category_id is not None
        and conn.execute(
            "select 1 from categories where id = %s and archived_at is null for share",
            (category_id,),
        ).fetchone()
        is None
    ):
        raise LookupError("categoria inexistente ou arquivada")
    cur = conn.execute(
        "update transactions set category_id = %s, category_source = %s where id = %s and ("
        " %s = 'user' or category_source is null or category_source not in ('user', 'installment')"
        " or (category_source = 'installment' and %s = 'installment'))",
        (category_id, source, tx_id, source, source),
    )
    return cur.rowcount == 1


def move_mapped(
    conn: Connection[Any], destinos: Mapping[str, UUID], origem: CategorySource = "map"
) -> int:
    """Tira de `outros` o que o mapa padrão agora manda para outra categoria (A-T33), em qualquer
    mês. Só a origem pedida e a própria linha da chave `outros` (juntada em outra, nada muda). O que
    tem linha no mapa do usuário fica, mesmo com o destino arquivado. Devolve quantas moveu.
    Upper and lower case do not matter; the source becomes `map` (A-T40)."""
    return conn.execute(
        "update transactions t set category_id = d.id, category_source = 'map'"
        " from unnest(%s::text[], %s::uuid[]) as d(provedor, id), categories o"
        " where o.default_key = 'outros' and t.category_id = o.id and t.category_source = %s"
        " and lower(t.provider_category) = lower(d.provedor) and d.id <> o.id"
        " and not exists (select from provider_category_map m"
        " where m.user_id = t.user_id and lower(m.provider_category) = lower(t.provider_category))",
        (list(destinos), list(destinos.values()), origem),
    ).rowcount


def set_internal(
    conn: Connection[Any],
    tx_id: UUID,
    kind: InternalKind | None,
    source: InternalSource,
    pair_id: UUID | None,
) -> bool:
    """Como `set_category`: `auto` não desfaz o que o usuário decidiu."""
    cur = conn.execute(
        "update transactions set internal_kind = %s, internal_source = %s,"
        " internal_pair_id = %s"
        " where id = %s and (%s = 'user' or internal_source is distinct from 'user')",
        (kind, source, pair_id, tx_id, source),
    )
    return cur.rowcount == 1


def undo_internal(conn: Connection[Any], tx_id: UUID) -> bool:
    """Desfaz a marca interna da transação e a do outro lado do par (decisão do usuário).

    Toma a trava do usuário antes de ler o par (a mesma de `lock_categorization`): dois pedidos
    para lados opostos do mesmo par não travam as linhas em ordem inversa (deadlock); o segundo
    espera, relê o par já desfeito e só toca a própria linha. `False` se não é do usuário."""
    categories.lock_categorization(conn)
    row = conn.execute(
        "select internal_pair_id from transactions where id = %s", (tx_id,)
    ).fetchone()
    if row is None:
        return False
    for lado in sorted({tx_id, *([row[0]] if row[0] else [])}):  # ordem estável
        set_internal(conn, lado, None, "user", None)
    return True


def get_transaction(conn: Connection[Any], id: UUID) -> Transaction | None:
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute("select * from transactions where id = %s", (id,)).fetchone()


def get_by_provider_id(
    conn: Connection[Any], account_id: UUID, provider_tx_id: str
) -> Transaction | None:
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions where account_id = %s and provider_tx_id = %s",
            (account_id, provider_tx_id),
        ).fetchone()


def list_month(conn: Connection[Any], month: date) -> list[Transaction]:
    """Transações do mês de competência (o 1º dia do mês); sem competência, vale a data."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions"
            " where coalesce(competence_month, date_trunc('month', date)::date)"
            " = date_trunc('month', %s::date)::date"
            " order by date, id",
            (month,),
        ).fetchall()


def list_by_date(conn: Connection[Any], month: date) -> list[Transaction]:
    """Transactions dated in the month, whatever the competence month (Início, Gastos; A-T32f)."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions"
            " where date >= date_trunc('month', %(m)s::date)"
            " and date < date_trunc('month', %(m)s::date) + interval '1 month'"
            " order by date, id",
            {"m": month},
        ).fetchall()


def list_installments(conn: Connection[Any]) -> list[Transaction]:
    """Parcelas de compras de cartão ainda ativas, de qualquer mês (A-T34a)."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select t.* from transactions t join accounts a on a.id = t.account_id"
            " where a.kind = 'credit_card' and t.removed_at is null and t.internal_kind is null"
            " and t.amount < 0 and t.installment_total > 1"
            " and t.installment_no between 1 and t.installment_total order by t.date, t.id"
        ).fetchall()


def list_reversed_installments(conn: Connection[Any], account_id: UUID) -> list[Transaction]:
    """The account's reversed installments that still have a purchase key (A-T39)."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions where account_id = %s and removed_at is not null"
            " and purchase_key is not null order by date, id",
            (account_id,),
        ).fetchall()


def list_by_purchase_key(conn: Connection[Any], key: str) -> list[Transaction]:
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions where purchase_key = %s order by installment_no, id",
            (key,),
        ).fetchall()


def list_by_bill(conn: Connection[Any], account_id: UUID, bill_id: UUID) -> list[Transaction]:
    """As transações da conta ligadas à fatura pelo `bill_id`, em qualquer data (A-T13)."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions where account_id = %s and bill_id = %s order by date, id",
            (account_id, bill_id),
        ).fetchall()


def list_unbilled(conn: Connection[Any], account_id: UUID) -> list[Transaction]:
    """The account's active transactions without a bill, or in a bill without a due date (A-T35)."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select t.* from transactions t left join bills b on b.id = t.bill_id"
            " where t.account_id = %s and t.removed_at is null and b.due_date is null"
            " order by t.date, t.id",
            (account_id,),
        ).fetchall()


def list_by_merchant_from(
    conn: Connection[Any], merchant_norm: str, from_month: date
) -> list[Transaction]:
    """Transações do estabelecimento com competência a partir do mês dado (reapply, A-T18)."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions where merchant_norm = %s"
            " and coalesce(competence_month, date_trunc('month', date)::date)"
            " >= date_trunc('month', %s::date)::date"
            " order by coalesce(competence_month, date_trunc('month', date)::date), date, id",
            (merchant_norm, from_month),
        ).fetchall()


def active_provider_ids(conn: Connection[Any], account_id: UUID, since: date) -> set[str]:
    """Ids do provedor ainda ativos na janela: os que sumirem do provedor viram estorno (R4)."""
    rows = conn.execute(
        "select provider_tx_id from transactions"
        " where account_id = %s and date >= %s and removed_at is null",
        (account_id, since),
    ).fetchall()
    return {r[0] for r in rows}


def mark_removed(conn: Connection[Any], account_id: UUID, provider_tx_ids: set[str]) -> int:
    cur = conn.execute(
        "update transactions set removed_at = now()"
        " where account_id = %s and provider_tx_id = any(%s) and removed_at is null",
        (account_id, list(provider_tx_ids)),
    )
    return cur.rowcount


def auto_internal_ids(conn: Connection[Any]) -> set[UUID]:
    """Transações com marca interna automática (`auto` e `internal_kind`), inclusive estornadas."""
    rows = conn.execute(
        "select id from transactions where internal_source = 'auto' and internal_kind is not null"
    ).fetchall()
    return {r[0] for r in rows}


def has_any_transaction(conn: Connection[Any], account_id: UUID) -> bool:
    """Existe transação da conta, inclusive estornada (`removed_at` preenchido)."""
    row = conn.execute(
        "select exists (select 1 from transactions where account_id = %s)", (account_id,)
    ).fetchone()
    return bool(row and row[0])


def oldest_active_pending_date(conn: Connection[Any], account_id: UUID) -> date | None:
    """A menor `date` entre as pendentes ativas da conta; `None` sem pendência."""
    row = conn.execute(
        "select min(date) from transactions"
        " where account_id = %s and status = 'pending' and removed_at is null",
        (account_id,),
    ).fetchone()
    return row[0] if row else None


def list_active_from(conn: Connection[Any], since: date) -> list[Transaction]:
    """Transações ativas do usuário, de todas as contas, com data de lançamento >= `since`."""
    with conn.cursor(row_factory=class_row(Transaction)) as cur:
        return cur.execute(
            "select * from transactions where removed_at is null and date >= %s order by date, id",
            (since,),
        ).fetchall()
