"""Uma rodada de sincronização (design, "Sync run", passos 1 a 4 e 6; ADR-04).

Cada usuário em `user_session` (com a trava de categorização), cada conexão num savepoint.
Ponto de extensão: as etapas novas entram em `_sync_connection` (A-T13a2, em `sync/accounts.py`;
A-T13b) ou depois do laço de conexões em `_sync_user` (A-T13i), recebendo o `Ctx`.
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from finapp.db import system_session, user_session
from finapp.db.repos import accounts, categories, connections, raw, sync_runs, transactions, users
from finapp.db.repos.accounts import AccountKind, Bill
from finapp.db.repos.connections import Connection
from finapp.db.repos.transactions import TxIn
from finapp.notify import alerts
from finapp.notify.alerts import Sender
from finapp.providers.base import DataProvider, ProviderAccount, ProviderItem
from finapp.sync import accounts as etapas
from finapp.sync import internal, seed
from finapp.sync.derive import Deriver

_log = logging.getLogger("finapp.sync.runner")

OVERLAP = timedelta(days=10)
IMPORTED_KINDS: dict[str, AccountKind] = {k: k for k in ("checking", "credit_card", "loan")}  # R1
ERROR_SYNC = "falha na sincronização"  # sem detalhe: a mensagem aparece na tela e no e-mail
ERROR_LOGIN = "login ou consentimento expirado: reconecte"
_TX_FIELDS = {"date", "amount", "description", "status", "installment_no", "installment_total"}


@dataclass
class RunStats:
    """Só contagens (NF6), gravadas em `sync_runs.stats`."""

    users: int = 0
    connections_ok: int = 0
    connections_skipped: int = 0
    connections_error: int = 0
    accounts: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0


def months_back(today: date, months: int) -> date:
    """O mesmo dia `months` meses antes; sem esse dia no mês, o último dia do mês (#25)."""
    total = today.year * 12 + today.month - 1 - months
    ano, mes = divmod(total, 12)
    return date(ano, mes + 1, min(today.day, calendar.monthrange(ano, mes + 1)[1]))


def account_since(
    today: date, has_any: bool, last_success_at: datetime | None, oldest_pending: date | None
) -> date:
    """Início da busca de uma conta (#47, #51): 12 meses sem histórico local; senão, o último
    sucesso da conexão menos 10 dias, recuando até a pendência ativa mais antiga.

    `last_success_at` vem em UTC e `today` é a data local do chamador: perto da meia-noite o
    início pode variar um dia em relação ao fuso local, e a sobreposição de 10 dias absorve."""
    if not has_any or last_success_at is None:
        return months_back(today, 12)
    inicio = (last_success_at - OVERLAP).date()
    if oldest_pending is not None and oldest_pending < inicio:
        return oldest_pending
    return inicio


def should_skip(c: Connection, item: ProviderItem) -> bool:
    """Pula só com sucesso anterior, sem erro aberto e a mesma data do item; na dúvida, importa."""
    return (
        c.last_success_at is not None
        and c.error_since is None
        and item.updated_at is not None
        and item.updated_at == c.provider_updated_at
    )


@dataclass
class Ctx:
    """O que toda etapa recebe (a A-T13a2 e a A-T13b acrescentam campos aqui)."""

    conn: Any
    provider: DataProvider
    today: date
    now: datetime
    stats: RunStats
    derive: Deriver = field(init=False)  # A-T13b: um por conexão


def run(
    provider: DataProvider,
    today: date,
    *,
    connection_id: UUID | None = None,
    now: datetime | None = None,
    sender: Sender | None = None,
) -> RunStats:
    """Uma rodada para todos os usuários (ou só a conexão `connection_id`)."""
    stats = RunStats()
    sender = sender or alerts.default_sender()
    with system_session() as conn:
        run_id = sync_runs.start_run(conn)
        user_ids = users.sync_user_ids(conn)
    _log.info("rodada iniciada", extra={"event": "sync.start", "run_id": run_id})
    try:
        for user_id in user_ids:
            antes = replace(stats)  # um erro fora do savepoint desfaz a transação do usuário
            stats.users += 1
            with user_session(user_id) as conn:
                categories.lock_categorization(conn)
                ctx = Ctx(conn, provider, today, now or datetime.now(UTC), stats)
                _sync_user(ctx, connection_id)
                alerts.connection_errors(conn, user_id, sender)  # R5, NF20
    except BaseException:  # nunca deixa a rodada em "running"; a exceção continua subindo
        _restore(stats, antes)  # as contagens do usuário desfeito não valem
        try:
            with system_session() as conn:
                sync_runs.finish_run(conn, run_id, "error", asdict(stats))
        except Exception:  # a exceção original é a que importa; aqui só o evento, sem dados
            _log.error("rodada não finalizada", extra={"event": "sync.finish_failed"})
        _log.error(
            "rodada terminada", extra={"event": "sync.end", "run_id": run_id, "status": "error"}
        )
        raise
    status = "partial" if stats.connections_error else "ok"
    with system_session() as conn:
        sync_runs.finish_run(conn, run_id, status, asdict(stats))
    _log.info("rodada terminada", extra={"event": "sync.end", "run_id": run_id, "status": status})
    return stats


def _restore(stats: RunStats, antes: RunStats) -> None:
    for campo, valor in asdict(antes).items():
        setattr(stats, campo, valor)


def _sync_user(ctx: Ctx, only: UUID | None) -> None:
    ok_antes = ctx.stats.connections_ok
    pedidas = [c for c in connections.list_connections(ctx.conn) if only in (None, c.id)]
    for c in pedidas:
        antes = replace(ctx.stats)
        try:
            with ctx.conn.transaction():  # savepoint: um erro desfaz só esta conexão
                ok = _sync_connection(ctx, c)
        except Exception:  # qualquer falha da conexão vira `last_error`
            _restore(ctx.stats, antes)  # o savepoint desfez as linhas contadas
            _log.warning("conexão falhou", extra={"event": "sync.connection", "status": "error"})
            ok = False
            connections.mark_error(ctx.conn, c.id, ERROR_SYNC, ctx.now)
        if not ok:
            ctx.stats.connections_error += 1
    movidas = _move_from_outros(ctx) if pedidas else 0  # A-T33: mesmo se puladas
    # Só pulou ou falhou e nada foi movido: nada mudou, evita ler tudo.
    if ctx.stats.connections_ok > ok_antes or movidas:
        internal.sync_internal(ctx.conn)  # A-T13i: com tudo de todas as conexões já gravado


def _move_from_outros(ctx: Ctx) -> int:
    """Num savepoint: uma falha aqui não desfaz a importação nem para a rodada (A-T33)."""
    try:
        with ctx.conn.transaction():
            return seed.move_from_outros(ctx.conn)
    except Exception:
        _log.warning("categorias não movidas", extra={"event": "sync.move", "status": "error"})
        return 0


def _sync_connection(ctx: Ctx, c: Connection) -> bool:
    """Etapas de uma conexão. `False` = erro já gravado (o savepoint fica)."""
    item = ctx.provider.get_item(c.provider_item_id)
    if item.status == "login_error":
        connections.mark_error(ctx.conn, c.id, ERROR_LOGIN, ctx.now)
        return False
    if should_skip(c, item):
        ctx.stats.connections_skipped += 1
        return True
    ctx.derive = Deriver(ctx.conn, ctx.today)  # categorias padrão e configuração
    recebidas: set[str] = set()
    locais: dict[str, UUID] = {}
    ignoradas: set[str] = set()  # contas de tipo não importado: o empréstimo delas vai à sintética
    for acc in ctx.provider.list_accounts(c.provider_item_id):
        recebidas.add(acc.id)
        kind = IMPORTED_KINDS.get(acc.kind)
        if kind is not None:
            account_id = locais[acc.id] = _sync_account(ctx, c, acc, kind)
            _sync_transactions(ctx, c, account_id, acc.id)
            if kind == "credit_card":
                faturas = _sync_bills(ctx, c, account_id, acc.id)
                ctx.derive.unbilled(account_id, faturas)
                ctx.derive.group(account_id)
            ctx.derive.flush()  # categoria com a competência final (depois das faturas)
        else:
            ignoradas.add(acc.id)
    emprestimos: set[str] = set()
    for loan in ctx.provider.list_loans(c.provider_item_id):
        _, conta = etapas.sync_loan(ctx.conn, c.id, loan, locais, frozenset(ignoradas))
        recebidas.add(conta)
        emprestimos.add(loan.id)
    # Só depois das listagens completas: uma falha antes daqui desfaz a conexão sem marcar nada.
    accounts.mark_missing_accounts(ctx.conn, c.id, recebidas)
    accounts.mark_missing_loans(ctx.conn, c.id, emprestimos)
    connections.mark_success(ctx.conn, c.id, ctx.now, item.updated_at)
    ctx.stats.connections_ok += 1
    return True


def _sync_account(ctx: Ctx, c: Connection, acc: ProviderAccount, kind: AccountKind) -> UUID:
    raw.upsert_raw(ctx.conn, c.id, "account", acc.id, acc.raw)
    balance_at = ctx.now if acc.balance is not None else None
    local = accounts.upsert_account(
        ctx.conn, c.id, acc.id, kind, acc.name, acc.balance, acc.credit_limit, balance_at
    )
    ctx.stats.accounts += 1
    return local.id


def _sync_bills(ctx: Ctx, c: Connection, account_id: UUID, provider_account_id: str) -> list[Bill]:
    """One `sync_bill` call per bill; with new dates, redoes the linked transactions. Returns the
    bills listed in this run."""
    gravadas: list[Bill] = []
    locais = {b.provider_bill_id: b for b in accounts.list_bills(ctx.conn, account_id)}
    for bill in ctx.provider.list_bills(provider_account_id):
        gravada = etapas.sync_bill(ctx.conn, c.id, account_id, bill)
        ctx.derive.bill(locais.get(bill.id), gravada)
        gravadas.append(gravada)
    return gravadas


def _sync_transactions(ctx: Ctx, c: Connection, account_id: UUID, provider_account_id: str) -> None:
    """Grava o bruto, depois a transação; as ativas da janela que não vieram viram estorno (R4)."""
    conn, stats = ctx.conn, ctx.stats
    since = account_since(
        ctx.today,
        transactions.has_any_transaction(conn, account_id),
        c.last_success_at,
        transactions.oldest_active_pending_date(conn, account_id),
    )
    vencimentos = {b.id: b.due_date for b in accounts.list_bills(conn, account_id)}
    vistos: set[str] = set()
    for tx in ctx.provider.list_transactions(provider_account_id, since):
        raw.upsert_raw(conn, c.id, "transaction", tx.id, tx.raw)
        fatura = accounts.ensure_bill(conn, account_id, tx.bill_id) if tx.bill_id else None
        campos = tx.model_dump(include=_TX_FIELDS)
        txin = TxIn(**campos, provider_tx_id=tx.id, provider_category=tx.category, bill_id=fatura)
        antes = transactions.get_by_provider_id(conn, account_id, tx.id)  # A-T13c: estado anterior
        r = transactions.upsert_transaction(conn, account_id, txin)
        ctx.derive.compras.note(r.id, antes)
        vistos.add(tx.id)
        venc = vencimentos.get(fatura) if fatura else None
        ctx.derive.transaction(r.id, venc, r.outcome == "updated")
        setattr(stats, r.outcome, getattr(stats, r.outcome) + 1)
    sumidos = transactions.active_provider_ids(conn, account_id, since) - vistos
    for pid in sumidos:
        sumido = transactions.get_by_provider_id(conn, account_id, pid)
        assert sumido is not None
        ctx.derive.compras.note(sumido.id, sumido)
    stats.removed += transactions.mark_removed(conn, account_id, sumidos)
