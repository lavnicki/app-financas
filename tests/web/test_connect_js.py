"""O `onSuccess` do Pluggy Connect cadastra o item em POST /conexoes (#231), com o JS no node."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from finapp.web import main

SCRIPT = Path(main.__file__).parent / "static" / "connect.js"

HARNESS = r"""
const fs = require("fs");
const chamadas = [];
const ouvintes = {};
let opcoes = null;
const botao = {
  dataset: { cspNonce: "nonce-ficticio" }, disabled: false,
  addEventListener: (t, f) => { ouvintes[t] = f; },
};
const aviso = { textContent: "", hidden: true };
const criar = (tag) => ({ tag, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } });
global.document = { getElementById: (id) => (id === "conectar" ? botao : aviso),
                    createElement: criar };
const nonceDe = (tag) => document.createElement(tag).attrs.nonce || null;
const estilos = {};
const falhaInit = process.argv[4] === "falha";
global.window = {
  location: { reload: () => chamadas.push({ reload: true }) },
  PluggyConnect: function (o) {
    opcoes = o;
    this.init = () => {
      estilos.style = nonceDe("style");
      estilos.div = nonceDe("div");
      if (falhaInit) return Promise.reject(new Error("render"));
      o.onOpen();
      estilos.depoisDeAbrir = nonceDe("style");
      return Promise.resolve();
    };
  },
};
global.fetch = (url, init) => {
  chamadas.push({ url, method: (init || {}).method, headers: (init || {}).headers,
                  body: (init || {}).body });
  return Promise.resolve({ ok: true, json: () => Promise.resolve({ token: "tok-ficticio" }) });
};
(0, eval)(fs.readFileSync(process.argv[2], "utf8"));
const espera = () => new Promise((r) => setTimeout(r, 20));
(async () => {
  ouvintes.click();
  await espera();
  estilos.restaurado = document.createElement === criar;
  if (!falhaInit) opcoes.onSuccess(JSON.parse(process.argv[3]));
  await espera();
  console.log(JSON.stringify({ chamadas, aviso, estilos, nonce: opcoes.cspNonce,
                               token: opcoes.connectToken }));
})();
"""


def _node() -> str:
    exe = shutil.which("node")
    if exe is None:
        if os.environ.get("CI"):
            pytest.fail("node ausente no CI")
        pytest.skip("node ausente no PATH")
    return exe


def _rodar(tmp_path: Path, dados: Any, modo: str = "ok") -> dict[str, Any]:
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [_node(), str(harness), str(SCRIPT), json.dumps(dados), modo],
        capture_output=True, text=True, timeout=30, check=True,
    )  # fmt: skip
    return json.loads(proc.stdout)  # type: ignore[no-any-return]


def test_on_success_envia_post_para_conexoes_com_o_item_recebido(tmp_path: Path) -> None:
    out = _rodar(tmp_path, {"item": {"id": "item-ficticio-1"}})
    assert out["token"] == "tok-ficticio"
    assert out["nonce"] == "nonce-ficticio"
    token, cadastro, reload = out["chamadas"]
    assert (token["url"], token["method"]) == ("/conexoes/token", "POST")
    assert cadastro["url"] == "/conexoes"
    assert cadastro["method"] == "POST"
    assert cadastro["headers"] == {"Content-Type": "application/x-www-form-urlencoded"}
    assert cadastro["body"] == "itemId=item-ficticio-1"  # formato lido por `form.get("itemId")`
    assert reload == {"reload": True}


def test_on_success_sem_item_nao_posta_e_avisa(tmp_path: Path) -> None:
    out = _rodar(tmp_path, {})
    assert [c.get("url") for c in out["chamadas"]] == ["/conexoes/token"]
    assert out["aviso"]["hidden"] is False


def test_estilo_do_modal_recebe_o_nonce_so_ate_abrir(tmp_path: Path) -> None:
    # #186: sem o nonce a CSP bloqueia o CSS do modal, e o "carregando" fica por cima para sempre.
    estilos = _rodar(tmp_path, {"item": {"id": "item-ficticio-1"}})["estilos"]
    assert estilos == {
        "style": "nonce-ficticio",
        "div": None,
        "depoisDeAbrir": None,
        "restaurado": True,
    }


def test_falha_ao_abrir_o_modal_avisa_e_restaura(tmp_path: Path) -> None:
    out = _rodar(tmp_path, {}, "falha")
    assert out["estilos"] == {"style": "nonce-ficticio", "div": None, "restaurado": True}
    assert out["aviso"]["hidden"] is False
