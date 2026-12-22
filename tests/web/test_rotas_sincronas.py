"""Nenhuma rota pode ser `async def`: o psycopg é síncrono e travaria o event loop (#146).

Percorre o `router` de cada módulo de `finapp.web.routes`, como o `create_app` faz: no FastAPI
recente `app.routes` esconde os routers incluídos, e o filtro por `APIRoute` só acharia a raiz.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from fastapi import APIRouter
from fastapi.routing import APIRoute

from finapp.web import routes


def _rotas() -> list[APIRoute]:
    achadas: list[APIRoute] = []
    for info in pkgutil.iter_modules(routes.__path__):
        module = importlib.import_module(f"{routes.__name__}.{info.name}")
        if isinstance(router := getattr(module, "router", None), APIRouter):
            achadas += [r for r in router.routes if isinstance(r, APIRoute)]
    return achadas


def test_nenhuma_rota_e_async() -> None:
    rotas = _rotas()
    caminhos = {r.path for r in rotas}
    assert {"/categorias", "/conexoes"} <= caminhos  # o teste enxerga os routers de tela
    async_ = [r.path for r in rotas if inspect.iscoroutinefunction(r.endpoint)]
    assert async_ == [], async_
