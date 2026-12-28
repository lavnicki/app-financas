"""Ponto de entrada `finapp`. Cada subcomando ganha implementação na sua própria tarefa."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NoReturn
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from pydantic import ValidationError

from finapp import users
from finapp.config import Settings, get_settings
from finapp.db import DatabaseError, close_pool, init_pool, migrate
from finapp.providers.base import DataProvider

COMMANDS: dict[str, str] = {
    "migrate": "aplica as migrações do banco",
    "sync": "uma rodada de sincronização com o provedor",
    "dev": "sobe o app local com o provider fictício",
    "user": "gerencia usuários (invite, list)",
    "report": "gera relatórios",
    "dump-shape": "exporta o formato dos dados do provedor (sem dados reais)",
    "serve": "sobe o servidor web (uvicorn, porta 8080)",
    "backup": "dump semanal do banco para o bucket de backups (RK3)",
}

# Porta fixa do contêiner (ver Dockerfile). O app só é importado quando `serve` roda.
SERVE_APP = "finapp.web.main:app"
SERVE_HOST = "0.0.0.0"  # noqa: S104 (dentro do contêiner, o tráfego chega pela rede do Cloud Run)
SERVE_PORT = 8080

# `--provider fake`: as fixtures fictícias do repositório, achadas a partir deste arquivo (ou de
# `FINAPP_FIXTURES_DIR`), não do diretório atual.
FIXTURES_ENV = "FINAPP_FIXTURES_DIR"


def _fake_fixtures() -> Path:
    """Lê `FINAPP_FIXTURES_DIR` na hora da chamada (não na importação)."""
    return Path(
        os.environ.get(FIXTURES_ENV)
        or Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "pluggy"
    )


BRASILIA = timezone(timedelta(hours=-3))  # o "hoje" da rodada é o do Brasil, não o do contêiner

# Senha de login do papel `finapp_app`, usada só pela migração 0000. Em `test` pode faltar.
APP_PASSWORD_ENV = "FINAPP_APP_DB_PASSWORD"  # noqa: S105 (nome da variável, não a senha)


def _month_arg(valor: str) -> str:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", valor):
        raise argparse.ArgumentTypeError("use o formato AAAA-MM (mês de 01 a 12)")
    return valor


def _settings(comando: str) -> Settings | None:
    # Nenhuma mensagem de erro pode trazer valores (senha, URL, chaves): só nomes e SQLSTATE.
    try:
        return get_settings()
    except ValidationError as exc:
        campos = ", ".join(str(e["loc"][0]) for e in exc.errors() if e["loc"])
        print(f"finapp {comando}: configuração inválida ou ausente: {campos}", file=sys.stderr)
        return None


def _migrate() -> int:
    settings = _settings("migrate")
    if settings is None:
        return 1
    params: dict[str, str | None] = {}
    password = os.environ.get(APP_PASSWORD_ENV)
    if password:
        params["app_password"] = password
    elif settings.env == "test":
        params["app_password"] = None
    try:
        aplicadas = migrate.run(settings.db_url, params)
    except migrate.MissingParameterError as exc:
        print(f"finapp migrate: {exc} (defina {APP_PASSWORD_ENV})", file=sys.stderr)
        return 1
    except DatabaseError as exc:
        codigo = exc.sqlstate or "sem SQLSTATE"
        print(f"finapp migrate: falhou ({type(exc).__name__}, {codigo})", file=sys.stderr)
        return 1
    print(f"finapp migrate: {', '.join(aplicadas) or 'nada a aplicar'}")
    return 0


class _Parser(argparse.ArgumentParser):
    """Erro de sintaxe sem ecoar argumentos (e-mail, nome): a saída do job vai para o log."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: argumentos inválidos (valores omitidos)\n")


def _user(args: argparse.Namespace) -> int:
    # Job avulso com a URL do `finapp_migrator` (A-T30); no log, só id, papel e data.
    comando = f"user {args.acao}"
    settings = _settings(comando)
    if settings is None:
        return 1
    try:
        if args.acao == "invite":
            user = users.invite(settings.db_url, args.email, args.name, owner=args.owner)
            print(f"finapp {comando}: usuário {user.id} ({user.role}) pronto")
            print(f"lembrete: {users.LEMBRETE}")
        else:
            todos = users.list_all(settings.db_url)
            for u in todos:
                print(f"{u.id}  {u.role:<6}  {u.created_at:%Y-%m-%d}")
            print(f"finapp {comando}: {len(todos)} usuário(s)")
    except users.InvalidEmailError as exc:
        print(f"finapp {comando}: {exc}", file=sys.stderr)
        return 1
    except DatabaseError as exc:
        codigo = exc.sqlstate or "sem SQLSTATE"
        print(f"finapp {comando}: falhou ({type(exc).__name__}, {codigo})", file=sys.stderr)
        return 1
    return 0


def _report(args: argparse.Namespace) -> int:
    # Import tardio (pool e rotas web). A saída traz só M1, M2 e o aviso de cada fatura.
    from datetime import date

    from finapp.db import close_pool, init_pool, system_session, user_session
    from finapp.db.repos import users as users_repo
    from finapp.web.format import brl
    from finapp.web.routes.report import build_report

    try:
        month = date(int(args.month[:4]), int(args.month[5:7]), 1)
        email = users.normalize_email(args.user)
    except users.InvalidEmailError:
        print("finapp report: --user inválido", file=sys.stderr)
        return 1
    settings = _settings("report")
    if settings is None:
        return 1
    try:
        init_pool(settings.db_url)
        try:
            with system_session() as conn:
                user_id = users_repo.id_by_email(conn, email)
            if user_id is None:
                print("finapp report: usuário não encontrado", file=sys.stderr)
                return 1
            with user_session(user_id) as conn:
                rep = build_report(conn, month)
        finally:
            close_pool()
    except DatabaseError as exc:
        codigo = exc.sqlstate or "sem SQLSTATE"
        print(f"finapp report: falhou ({type(exc).__name__}, {codigo})", file=sys.stderr)
        return 1
    taxa = "sem dados" if rep.correction_rate is None else f"{rep.correction_rate * 100:.0f}%"
    print(f"M1 (correção, meta <= 10%): {taxa}")
    m2 = rep.m2
    app, extratos, diff = (brl(v) for v in (m2.app_side, m2.statement_side, m2.diff))
    print(f"M2 (app {app} x extratos {extratos}, meta diff 0): diff {diff}")
    for c in rep.reconciliation:
        if c.diff != 0:
            print(f"NF10: fatura {c.bill_id} diverge em {brl(c.diff)}")
    return 0


def _provider(nome: str, settings: Settings) -> DataProvider | None:
    if nome == "fake":
        from finapp.providers.fake import FakeProvider

        if settings.env == "prod":  # fail-closed: sem FINAPP_ENV, vale prod
            print(
                "finapp sync: --provider fake recusado em prod (defina FINAPP_ENV=dev ou test)",
                file=sys.stderr,
            )
            return None
        fixtures = _fake_fixtures()
        if not fixtures.is_dir():
            print(f"finapp sync: fixtures não encontradas (defina {FIXTURES_ENV})", file=sys.stderr)
            return None
        return FakeProvider(fixtures)
    if not settings.pluggy_client_id or not settings.pluggy_client_secret:
        print("finapp sync: faltam as credenciais da Pluggy", file=sys.stderr)
        return None
    from finapp.providers.pluggy import PluggyProvider

    return PluggyProvider(settings.pluggy_client_id, settings.pluggy_client_secret)


def _sync(args: argparse.Namespace) -> int:
    # O job conecta como `finapp_sync` (`FINAPP_DB_URL` = secret `db-url-sync`). Só contagens.
    from finapp.sync import runner

    settings = _settings("sync")
    if settings is None:
        return 1
    provider = _provider(args.provider, settings)
    if provider is None:
        return 1
    init_pool(settings.db_url)
    try:
        stats = runner.run(provider, datetime.now(BRASILIA).date(), connection_id=args.connection)
    except DatabaseError as exc:
        codigo = exc.sqlstate or "sem SQLSTATE"
        print(f"finapp sync: falhou ({type(exc).__name__}, {codigo})", file=sys.stderr)
        return 1
    finally:
        close_pool()
    print(f"finapp sync: {stats.connections_ok} ok, {stats.connections_error} com erro")
    return 0  # conexão com erro não é falha do job: fica em `last_error` e vira aviso (R5)


DUMP_SHAPE_DIAS = 730  # pede dois anos: o que voltar mostra o tamanho do histórico (Q2)


def _dump_shape(args: argparse.Namespace) -> int:
    # Roda na máquina do dono, sem banco. Só a forma vai para o disco; na saída, só contagens.
    from finapp.providers.pluggy import PluggyError, PluggyProvider
    from finapp.providers.shape import collect, shape

    os.environ.setdefault("FINAPP_DB_URL", "")  # obrigatória em `Settings`, sem uso aqui
    settings = _settings("dump-shape")
    if settings is None:
        return 1
    if not settings.pluggy_client_id or not settings.pluggy_client_secret:
        print("finapp dump-shape: faltam as credenciais da Pluggy", file=sys.stderr)
        return 1
    hoje = datetime.now(BRASILIA).date()
    lendo: list[str] = []
    try:
        with PluggyProvider(settings.pluggy_client_id, settings.pluggy_client_secret) as pluggy:
            desde = hoje - timedelta(days=DUMP_SHAPE_DIAS)
            brutos = collect(pluggy, args.item, desde, lendo.append)
    except PluggyError as exc:  # mensagem fixa e nome fixo da leitura, sem dados (NF3)
        print(f"finapp dump-shape: {exc} ({lendo[-1]})", file=sys.stderr)
        return 1
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        for nome, registros in brutos.items():
            texto = json.dumps(shape(registros), ensure_ascii=False, indent=2, sort_keys=True)
            (args.out / f"{nome}.json").write_text(texto + "\n", encoding="utf-8")
            print(f"finapp dump-shape: {nome}: {len(registros)} registro(s)")
    except OSError:
        print("finapp dump-shape: não foi possível gravar em --out", file=sys.stderr)
        return 1
    return 0


def _backup() -> int:
    # O job conecta como `finapp_backup` (`FINAPP_DB_URL` = `db-url-backup`). Só nome e tamanho.
    from finapp import backup

    settings = _settings("backup")
    if settings is None:
        return 1
    bucket = os.environ.get(backup.BACKUP_BUCKET_ENV)
    if not bucket:
        print(f"finapp backup: defina {backup.BACKUP_BUCKET_ENV}", file=sys.stderr)
        return 1
    try:
        nome, tamanho = backup.run(
            settings.db_url, bucket, datetime.now(BRASILIA).date(), dict(os.environ)
        )
    except backup.BackupError as exc:
        print(f"finapp backup: {exc}", file=sys.stderr)
        return 1
    print(f"finapp backup: {nome} enviado ({tamanho} bytes)")
    return 0


def _serve() -> int:
    # Import tardio: uvicorn só é carregado aqui, e o módulo web só existe a partir da A-T15.
    import uvicorn

    uvicorn.run(SERVE_APP, host=SERVE_HOST, port=SERVE_PORT)
    return 0


# Modo local (A-T29): só o Postgres do compose, com o usuário e a conexão da fixture.
DEV_EMAIL = "dev@example.com"
DEV_HOSTS = ("localhost", "127.0.0.1")
DEV_HOST, DEV_PORT = "127.0.0.1", 8000


def _local_url(url: str) -> bool:
    """Só `localhost`/`127.0.0.1`; `host=`/`hostaddr=` na query poderiam desviar a conexão."""
    try:
        partes = urlsplit(url)
        host = partes.hostname
    except ValueError:
        return False
    desvio = {"host", "hostaddr", "service"} & set(parse_qs(partes.query))
    if desvio or any(os.environ.get(v) for v in ("PGHOSTADDR", "PGSERVICE")):
        return False  # o ambiente do libpq também poderia desviar a conexão
    return host in DEV_HOSTS and "," not in partes.netloc


def _dev_setup(url: str, fixtures: Path | None = None) -> UUID:
    """Migra o banco, cria o usuário e a conexão da fixture e sincroniza (tudo idempotente)."""
    from finapp.db import user_session
    from finapp.db.repos import connections
    from finapp.providers.fake import FakeProvider
    from finapp.sync import runner

    # Sem senha: o papel `finapp_app` compartilhado da instância local não muda.
    migrate.run(url, {"app_password": None})
    user = users.invite(url, DEV_EMAIL, "Dev Local")
    fixtures = fixtures or _fake_fixtures()
    provider = FakeProvider(fixtures)
    item_id = str(json.loads((fixtures / "item.json").read_text(encoding="utf-8"))["id"])
    item = provider.get_item(item_id)
    init_pool(url, local_role="finapp_app")
    try:
        with user_session(user.id) as conn:
            connections.upsert_connection(conn, item.id, item.institution, item.status)
    finally:
        close_pool()
    init_pool(url, local_role="finapp_sync")
    try:
        runner.run(provider, datetime.now(BRASILIA).date())
    finally:
        close_pool()
    return user.id


def _dev_app(url: str) -> object:
    """O app web com o pool como `finapp_app` (em vez do da URL, que aqui é administrativa)."""
    from contextlib import asynccontextmanager

    from finapp.web.main import create_app

    @asynccontextmanager
    async def lifespan(_: object) -> AsyncIterator[None]:
        init_pool(url, local_role="finapp_app")
        yield
        close_pool()

    app = create_app()
    app.router.lifespan_context = lifespan
    return app


def _dev() -> int:
    os.environ["FINAPP_ENV"] = "dev"  # o `X-Dev-User` só vale aqui; o padrão é `prod`
    settings = _settings("dev")
    if settings is None:
        return 1
    if not _local_url(settings.db_url):
        print("finapp dev: recusado: FINAPP_DB_URL deve apontar para localhost", file=sys.stderr)
        return 1
    fixtures = _fake_fixtures()
    if not fixtures.is_dir():
        print(f"finapp dev: fixtures não encontradas (defina {FIXTURES_ENV})", file=sys.stderr)
        return 1
    try:
        _dev_setup(settings.db_url, fixtures)
    except (DatabaseError, migrate.MissingParameterError) as exc:
        codigo = getattr(exc, "sqlstate", None) or "sem SQLSTATE"
        print(f"finapp dev: falhou ({type(exc).__name__}, {codigo})", file=sys.stderr)
        return 1
    print(f"finapp dev: http://{DEV_HOST}:{DEV_PORT}  (cabeçalho X-Dev-User: {DEV_EMAIL})")
    import uvicorn

    uvicorn.run(_dev_app(settings.db_url), host=DEV_HOST, port=DEV_PORT)  # type: ignore[arg-type]
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="finapp", description="App de finanças pessoais.")
    subcomandos = parser.add_subparsers(dest="comando", required=True)
    for nome, ajuda in COMMANDS.items():
        sub = subcomandos.add_parser(nome, help=ajuda)
        if nome == "report":
            sub.add_argument("--month", required=True, metavar="AAAA-MM", type=_month_arg)
            sub.add_argument("--user", required=True, metavar="EMAIL")
        if nome == "user":
            acoes = sub.add_subparsers(dest="acao", required=True)
            invite = acoes.add_parser("invite", help="cria o usuário (idempotente)")
            invite.add_argument("email")
            invite.add_argument("--name", help="nome de exibição")
            invite.add_argument("--owner", action="store_true", help="papel owner")
            acoes.add_parser("list", help="lista os usuários (id, papel, data)")
        elif nome == "sync":
            sub.add_argument("--connection", type=UUID, help="só esta conexão (id local)")
            sub.add_argument("--provider", choices=("fake", "pluggy"), default="pluggy")
        elif nome == "dump-shape":
            sub.add_argument(
                "--item", action="append", required=True, help="id do item (repetível)"
            )
            sub.add_argument("--out", type=Path, default=Path("dump-shape"), help="pasta de saída")

    args = parser.parse_args(argv)
    if args.comando == "migrate":
        return _migrate()
    if args.comando == "user":
        return _user(args)
    if args.comando == "report":
        return _report(args)
    if args.comando == "sync":
        return _sync(args)
    if args.comando == "serve":
        return _serve()
    if args.comando == "dev":
        return _dev()
    if args.comando == "dump-shape":
        return _dump_shape(args)
    return _backup()


if __name__ == "__main__":
    raise SystemExit(main())
