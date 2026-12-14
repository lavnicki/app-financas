"""Ponto de entrada `finapp`. Cada subcomando ganha implementação na sua própria tarefa."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from finapp.config import get_settings
from finapp.db import migrate

COMMANDS: dict[str, str] = {
    "migrate": "aplica as migrações do banco",
    "sync": "uma rodada de sincronização com o provedor",
    "dev": "sobe o app local com o provider fictício",
    "user": "gerencia usuários (invite, delete, export)",
    "report": "gera relatórios",
    "dump-shape": "exporta o formato dos dados do provedor (sem dados reais)",
}

NAO_IMPLEMENTADO = 2

# Senha de login do papel `finapp_app`, usada só pela migração 0000. Em `test` pode faltar.
APP_PASSWORD_ENV = "FINAPP_APP_DB_PASSWORD"  # noqa: S105 (nome da variável, não a senha)


def _migrate() -> int:
    settings = get_settings()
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
    if aplicadas:
        print(f"finapp migrate: aplicadas {', '.join(aplicadas)}")
    else:
        print("finapp migrate: nada a aplicar")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finapp", description="App de finanças pessoais.")
    subcomandos = parser.add_subparsers(dest="comando", required=True)
    for nome, ajuda in COMMANDS.items():
        subcomandos.add_parser(nome, help=ajuda)

    args = parser.parse_args(argv)
    if args.comando == "migrate":
        return _migrate()
    print(f"finapp {args.comando}: não implementado", file=sys.stderr)
    return NAO_IMPLEMENTADO


if __name__ == "__main__":
    raise SystemExit(main())
