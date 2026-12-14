"""Roda todos os checks do repositório, igual no Windows e no Linux.

Uso: python scripts/check.py

Usa o mesmo interpretador que executou o script (rode com o Python da .venv),
para e devolve o código de saída do primeiro check que falhar.
"""

from __future__ import annotations

import subprocess
import sys

CHECKS: list[tuple[str, list[str]]] = [
    ("ruff check", ["-m", "ruff", "check", "."]),
    ("ruff format", ["-m", "ruff", "format", "--check", "."]),
    ("mypy", ["-m", "mypy"]),
    ("pytest", ["-m", "pytest", "--cov=finapp"]),
]


def main() -> int:
    for name, args in CHECKS:
        print(f"==> {name}", flush=True)
        result = subprocess.run([sys.executable, *args], check=False)  # noqa: S603
        if result.returncode != 0:
            print(f"FALHOU: {name} (código {result.returncode})", file=sys.stderr)
            return result.returncode
    print("OK: todos os checks passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
