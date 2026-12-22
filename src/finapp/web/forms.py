"""Leitura do corpo de formulário como dependência assíncrona.

As rotas ficam `def` (o FastAPI as roda no threadpool, pois o psycopg é síncrono)
e recebem só o dict já lido.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from urllib.parse import parse_qs

from fastapi import Request

FormReader = Callable[[Request], Awaitable[dict[str, str]]]


def form_reader(max_num_fields: int) -> FormReader:
    async def _read(request: Request) -> dict[str, str]:
        corpo = (await request.body()).decode("utf-8", "replace")
        dados = parse_qs(corpo, max_num_fields=max_num_fields)
        return {k: v[0] for k, v in dados.items()}

    return _read


_form = form_reader(20)
