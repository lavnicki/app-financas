"""Visual D: botão de tema e paletas (A-T32a), com o `tema.js` rodando no node."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from finapp.web import main
from finapp.web.deps import templates

STATIC = Path(main.__file__).parent / "static"
HARNESS = r"""
const fs = require("fs");
const [, , script, inicial, modo] = process.argv;
const dados = inicial === "-" ? {} : { tema: inicial };
const bloqueado = () => { throw new Error("bloqueado"); };
global.localStorage = modo === "bloqueado"
  ? { getItem: bloqueado, setItem: bloqueado }
  : { getItem: (k) => dados[k] ?? null, setItem: (k, v) => { dados[k] = v; } };
const el = () => ({ attrs: {}, hidden: true, ouvintes: {},
  setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; },
  addEventListener(t, f) { this.ouvintes[t] = f; } });
const raiz = el(), botao = el(), passos = [];
let pronto = null, montado = false;
global.document = { documentElement: raiz, getElementById: () => (montado ? botao : null),
                    addEventListener: (t, f) => { pronto = f; } };
const foto = () => passos.push({ tema: raiz.attrs["data-theme"], salvo: dados.tema ?? null,
                                 rotulo: botao.attrs["aria-label"] ?? null, oculto: botao.hidden });
(0, eval)(fs.readFileSync(script, "utf8"));
foto();
montado = true; pronto(); foto();
botao.ouvintes.click(); foto();
botao.ouvintes.click(); foto();
console.log(JSON.stringify(passos));
"""


def _rodar(tmp_path: Path, inicial: str, modo: str = "ok") -> list[dict[str, Any]]:
    exe = shutil.which("node")
    if exe is None:
        if os.environ.get("CI"):
            pytest.fail("node ausente no CI")
        pytest.skip("node ausente no PATH")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [exe, str(harness), str(STATIC / "tema.js"), inicial, modo],
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
    )  # fmt: skip
    return json.loads(proc.stdout)  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    ("inicial", "temas"),
    [
        ("-", ["dark", "dark", "light", "dark"]),
        ("light", ["light", "light", "dark", "light"]),
        ("roxo", ["dark", "dark", "light", "dark"]),
    ],
)
def test_botao_alterna_e_guarda(tmp_path: Path, inicial: str, temas: list[str]) -> None:
    passos = _rodar(tmp_path, inicial)
    assert [p["tema"] for p in passos] == temas  # o 1º é antes de a página montar
    assert [p["salvo"] for p in passos[2:]] == temas[2:]
    destino = {"dark": "Usar tema claro", "light": "Usar tema escuro"}
    assert [p["rotulo"] for p in passos[1:]] == [destino[t] for t in temas[1:]]
    assert passos[1]["oculto"] is False


def test_sem_armazenamento_o_botao_ainda_troca(tmp_path: Path) -> None:
    passos = _rodar(tmp_path, "-", "bloqueado")
    assert [p["tema"] for p in passos] == ["dark", "dark", "light", "dark"]


def test_paletas_definem_as_mesmas_variaveis() -> None:
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    paletas = [
        set(re.findall(r"(--[\w-]+):", css.split(f':root[data-theme="{t}"] {{')[1].split("}")[0]))
        for t in ("dark", "light")
    ]
    assert paletas[0] == paletas[1]
    assert len(paletas[0]) > 10


def test_base_aplica_o_tema_antes_da_pintura_e_sem_estilo_inline() -> None:
    html = templates.get_template("base.html").render(request=None)
    assert 'data-theme="dark"' in html
    cabeca = html.split("</head>")[0]
    assert '<script src="/static/tema.js"></script>' in cabeca  # sem defer, antes do corpo
    assert '<button type="button" id="tema" hidden>' in html
    assert "style=" not in html
    assert "<style" not in html
