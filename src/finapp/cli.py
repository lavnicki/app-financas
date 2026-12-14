"""Ponto de entrada `finapp`. Cada subcomando ganha implementação na sua própria tarefa."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

COMMANDS: dict[str, str] = {
    "migrate": "aplica as migrações do banco",
    "sync": "uma rodada de sincronização com o provedor",
    "dev": "sobe o app local com o provider fictício",
    "user": "gerencia usuários (invite, delete, export)",
    "report": "gera relatórios",
    "dump-shape": "exporta o formato dos dados do provedor (sem dados reais)",
}

NAO_IMPLEMENTADO = 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finapp", description="App de finanças pessoais.")
    subcomandos = parser.add_subparsers(dest="comando", required=True)
    for nome, ajuda in COMMANDS.items():
        subcomandos.add_parser(nome, help=ajuda)

    args = parser.parse_args(argv)
    print(f"finapp {args.comando}: não implementado", file=sys.stderr)
    return NAO_IMPLEMENTADO


if __name__ == "__main__":
    raise SystemExit(main())
