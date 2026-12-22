"""Nenhuma rota pode ser `async def`: o psycopg é síncrono e travaria o event loop (#146)."""

from __future__ import annotations

import inspect

from fastapi.routing import APIRoute

from finapp.web.main import create_app


def test_nenhuma_rota_e_async() -> None:
    rotas = [r for r in create_app().routes if isinstance(r, APIRoute)]
    assert rotas
    async_ = [r.path for r in rotas if inspect.iscoroutinefunction(r.endpoint)]
    assert async_ == [], async_
