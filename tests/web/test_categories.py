"""Tela Categorias (A-T19; R6): criar, renomear, arquivar e juntar, com repositório simulado."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from finapp.db.repos import categories as repo
from finapp.web import deps, main
from finapp.web.routes import categories as rota

FALLBACK = uuid4()


class Conn:
    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


class Banco:
    """Categorias em memória, com as regras do repositório real (nome único sem caixa)."""

    def __init__(self) -> None:
        self.cats: dict[UUID, repo.Category] = {}
        self.chamadas: list[tuple[str, tuple[Any, ...]]] = []
        self.add("Outros", FALLBACK)
        self.mercado, self.comida = self.add("Mercado").id, self.add("Comida").id

    def add(self, nome: str, id: UUID | None = None) -> repo.Category:
        if any(c.name.lower() == nome.lower() for c in self.cats.values()):
            raise repo.DuplicateName(nome)
        c = repo.Category(
            id=id or uuid4(), user_id=uuid4(), name=nome, is_default=False,
            default_key="outros" if id == FALLBACK else None, merged_into=None, archived_at=None,
        )  # fmt: skip
        self.cats[c.id] = c
        return c

    def ativas(self, *ids: UUID) -> bool:
        return all(i in self.cats and self.cats[i].archived_at is None for i in ids)

    def list_categories(self, conn: Any, include_archived: bool = False) -> list[repo.Category]:
        return sorted(self.cats.values(), key=lambda c: c.name.lower())

    def create_category(self, conn: Any, name: str) -> repo.Category:
        self.chamadas.append(("criar", (name,)))
        return self.add(name)

    def rename_category(self, conn: Any, id: UUID, name: str) -> bool:
        if id not in self.cats:
            return False
        if any(c.name.lower() == name.lower() and c.id != id for c in self.cats.values()):
            raise repo.DuplicateName(name)
        self.cats[id] = self.cats[id].model_copy(update={"name": name})
        return True

    def archive_category(self, conn: Any, id: UUID) -> bool:
        if id not in self.cats:
            return False  # como o repositório real
        if id == FALLBACK:
            raise repo.FallbackArchiveError("fallback")
        self.cats[id] = self.cats[id].model_copy(update={"archived_at": datetime.now()})
        return True

    def merge_categories(self, conn: Any, origem: UUID, destino: UUID) -> None:
        self.chamadas.append(("juntar", (origem, destino)))
        if origem == destino or not self.ativas(origem, destino):
            raise repo.InvalidMergeError("inválida")
        self.cats[origem] = self.cats[origem].model_copy(
            update={"archived_at": datetime.now(), "merged_into": destino}
        )


@pytest.fixture
def banco(monkeypatch: pytest.MonkeyPatch) -> Banco:
    b = Banco()
    for nome in ("list_categories", "create_category", "rename_category"):
        monkeypatch.setattr(repo, nome, getattr(b, nome))
    monkeypatch.setattr(repo, "archive_category", b.archive_category)
    monkeypatch.setattr(repo, "merge_categories", b.merge_categories)
    return b


@pytest.fixture
def client(banco: Banco) -> TestClient:
    app = FastAPI()
    app.include_router(rota.router)
    app.dependency_overrides[deps.db_session] = lambda: Conn()
    return TestClient(app, follow_redirects=False)


def _post(client: TestClient, url: str, **form: str) -> Any:
    return client.post(url, data=form)


def test_listar_mostra_ativas_e_arquivadas(client: TestClient, banco: Banco) -> None:
    banco.archive_category(None, banco.comida)
    r = client.get("/categorias")
    assert r.status_code == 200
    assert "Mercado" in r.text
    assert "<h2>Arquivadas</h2>" in r.text
    assert r.text.count("<details") == 2  # uma por categoria ativa, sem tabela larga
    assert "<table" not in r.text


def test_criar_e_nome_unico_sem_caixa(client: TestClient, banco: Banco) -> None:
    assert _post(client, "/categorias", name="  Lazer  ").status_code == 303
    assert "Lazer" in [c.name for c in banco.cats.values()]
    r = _post(client, "/categorias", name="LAZER")
    assert r.status_code == 409
    assert "Já existe" in r.text
    assert _post(client, "/categorias", name="   ").status_code == 422
    assert _post(client, "/categorias", name="x" * 81).status_code == 422


def test_nome_e_escapado(client: TestClient, banco: Banco) -> None:
    _post(client, "/categorias", name="<b>x</b>")
    assert "<b>x</b>" not in client.get("/categorias").text


def test_renomear(client: TestClient, banco: Banco) -> None:
    assert (
        _post(client, f"/categorias/{banco.mercado}/renomear", name="Supermercado").status_code
        == 303
    )
    assert banco.cats[banco.mercado].name == "Supermercado"
    assert _post(client, f"/categorias/{banco.mercado}/renomear", name="comida").status_code == 409
    assert _post(client, f"/categorias/{uuid4()}/renomear", name="Novo").status_code == 404


def test_fallback_sem_botao_arquivar(client: TestClient, banco: Banco) -> None:
    html = client.get("/categorias").text  # o 409 seria invisível com hx-boost (htmx 2)
    assert f"/categorias/{banco.mercado}/arquivar" in html
    assert f"/categorias/{FALLBACK}/arquivar" not in html


def test_arquivar_e_fallback(client: TestClient, banco: Banco) -> None:
    assert _post(client, f"/categorias/{banco.comida}/arquivar").status_code == 303
    assert banco.cats[banco.comida].archived_at is not None
    assert _post(client, f"/categorias/{FALLBACK}/arquivar").status_code == 409


def test_juntar_move_e_arquiva_a_origem(client: TestClient, banco: Banco) -> None:
    r = _post(client, f"/categorias/{banco.mercado}/juntar", destino=str(banco.comida))
    assert r.status_code == 303
    assert banco.chamadas[-1] == ("juntar", (banco.mercado, banco.comida))
    assert banco.cats[banco.mercado].archived_at is not None
    assert banco.cats[banco.mercado].merged_into == banco.comida


@pytest.mark.parametrize("destino", ["", "lixo", "self", "arquivada", "outro-usuario"])
def test_juntar_invalido(client: TestClient, banco: Banco, destino: str) -> None:
    banco.archive_category(None, banco.comida)
    valor = {"self": str(banco.mercado), "arquivada": str(banco.comida)}.get(
        destino, str(uuid4()) if destino == "outro-usuario" else destino
    )
    r = _post(client, f"/categorias/{banco.mercado}/juntar", destino=valor)
    assert r.status_code == 422
    assert banco.cats[banco.mercado].archived_at is None


def test_arquivar_inexistente_e_404(client: TestClient) -> None:
    assert _post(client, f"/categorias/{uuid4()}/arquivar").status_code == 404


def test_juntar_origem_inexistente_e_422(client: TestClient, banco: Banco) -> None:
    r = _post(client, f"/categorias/{uuid4()}/juntar", destino=str(banco.comida))
    assert r.status_code == 422
    assert banco.cats[banco.comida].archived_at is None


def test_bug_do_repositorio_nao_vira_erro_de_negocio(
    client: TestClient, banco: Banco, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KeyError/ValueError de bug não são 409/422 (só as exceções próprias são capturadas)."""
    for exc in (KeyError("x"), ValueError("ciclo em merged_into")):

        def quebra(conn: Any, id: UUID, e: Exception = exc) -> bool:
            raise e

        monkeypatch.setattr(repo, "archive_category", quebra)
        with pytest.raises(type(exc)):
            _post(client, f"/categorias/{banco.comida}/arquivar")


def test_pagina_pede_confirmacao_ao_arquivar_e_juntar(client: TestClient) -> None:
    html = client.get("/categorias").text
    assert html.count('hx-confirm="Arquivar ') == 2  # o fallback não tem botão
    assert html.count('hx-confirm="Juntar ') == 3
    assert "onclick" not in html


def test_juntar_invalido_mostra_a_mensagem_e_o_cabecalho(client: TestClient, banco: Banco) -> None:
    r = _post(client, f"/categorias/{banco.mercado}/juntar", destino=str(uuid4()))
    assert r.status_code == 422
    assert "Escolha uma categoria de destino ativa e diferente da origem." in r.text
    assert r.headers["x-finapp-erro-html"] == "1"


def test_arquivar_inexistente_mostra_a_mensagem_e_o_cabecalho(client: TestClient) -> None:
    r = _post(client, f"/categorias/{uuid4()}/arquivar")
    assert r.status_code == 404
    assert "Categoria não encontrada." in r.text
    assert r.headers["x-finapp-erro-html"] == "1"


def test_arquivar_fallback_409_traz_o_cabecalho(client: TestClient) -> None:
    r = _post(client, f"/categorias/{FALLBACK}/arquivar")
    assert r.status_code == 409
    assert "destino padrão" in r.text
    assert r.headers["x-finapp-erro-html"] == "1"


def test_sucesso_e_422_json_e_500_nao_trazem_o_cabecalho(
    client: TestClient, banco: Banco, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "x-finapp-erro-html" not in client.get("/categorias").headers
    assert (
        "x-finapp-erro-html"
        not in _post(
            client, f"/categorias/{banco.mercado}/juntar", destino=str(banco.comida)
        ).headers
    )
    r = client.get("/categorias/nao-e-uuid/x")  # outra rota: 404 do FastAPI
    assert "x-finapp-erro-html" not in r.headers
    r = _post(client, "/categorias/nao-e-uuid/arquivar")  # 422 JSON de validação do FastAPI
    assert r.status_code == 422
    assert r.headers["content-type"].startswith("application/json")
    assert "x-finapp-erro-html" not in r.headers
    monkeypatch.setattr(repo, "list_categories", lambda *a, **k: 1 / 0)
    r = TestClient(client.app, raise_server_exceptions=False).get("/categorias")
    assert r.status_code == 500
    assert "x-finapp-erro-html" not in r.headers


def test_base_carrega_erros_js_e_forms_mantem_confirm_com_boost(client: TestClient) -> None:
    html = client.get("/categorias").text
    assert html.index("htmx-2.0.11.min.js") < html.index('<script src="/static/erros.js" defer>')
    forms = re.findall(r"<form [^>]*/(?:juntar|arquivar)\"[^>]*>", html)
    assert len(forms) == 5
    assert all('hx-boost="true"' in f and "hx-confirm=" in f for f in forms)
    assert 'hx-boost="false"' not in html
    assert "responseHandling" not in html
    js = (main.WEB_DIR / "static" / "erros.js").read_text(encoding="utf-8")
    assert "htmx:beforeSwap" in js
    assert "X-Finapp-Erro-Html" in js
    assert "[404, 409, 422]" in js


def test_fallback_vem_da_constante_do_repositorio(
    client: TestClient, banco: Banco, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repo, "FALLBACK_KEY", "padrao")
    html = client.get("/categorias").text
    assert html.count('hx-confirm="Arquivar ') == 3  # "outros" deixou de ser o fallback
