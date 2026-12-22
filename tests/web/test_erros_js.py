"""O listener `htmx:beforeSwap` de erros.js troca só o 4xx HTML marcado (#278), com o JS no node."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from finapp.web import main

SCRIPT = Path(main.__file__).parent / "static" / "erros.js"

HARNESS = r"""
const fs = require("fs");
const ouvintes = {};
global.document = { addEventListener: (t, f) => { ouvintes[t] = f; } };
(0, eval)(fs.readFileSync(process.argv[2], "utf8"));
const saidas = JSON.parse(process.argv[3]).map(([status, marcado]) => {
  const detail = {
    shouldSwap: false, isError: true,
    xhr: { status, getResponseHeader: (n) => (
      marcado && n === "X-Finapp-Erro-Html" ? "1" : null) },
  };
  ouvintes["htmx:beforeSwap"]({ detail });
  return { shouldSwap: detail.shouldSwap, isError: detail.isError };
});
console.log(JSON.stringify(saidas));
"""


def _node() -> str:
    exe = shutil.which("node")
    if exe is None:
        if os.environ.get("CI"):
            pytest.fail("node ausente no CI")
        pytest.skip("node ausente no PATH")
    return exe


def _rodar(tmp_path: Path, casos: list[tuple[int, bool]]) -> list[dict[str, Any]]:
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [_node(), str(harness), str(SCRIPT), json.dumps(casos)],
        capture_output=True, text=True, timeout=30, check=True,
    )  # fmt: skip
    return json.loads(proc.stdout)  # type: ignore[no-any-return]


@pytest.mark.parametrize("status", [404, 409, 422])
def test_4xx_marcado_e_trocado_e_deixa_de_ser_erro(tmp_path: Path, status: int) -> None:
    (out,) = _rodar(tmp_path, [(status, True)])
    assert out == {"shouldSwap": True, "isError": False}


@pytest.mark.parametrize("status", [404, 409, 422])
def test_4xx_sem_o_cabecalho_nao_e_alterado(tmp_path: Path, status: int) -> None:
    (out,) = _rodar(tmp_path, [(status, False)])
    assert out == {"shouldSwap": False, "isError": True}


def test_500_marcado_nao_e_trocado(tmp_path: Path) -> None:
    (out,) = _rodar(tmp_path, [(500, True)])
    assert out == {"shouldSwap": False, "isError": True}
