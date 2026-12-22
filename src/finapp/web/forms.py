"""Leitura do corpo de formulário como dependência assíncrona.

As rotas ficam `def` (o FastAPI as roda no threadpool, pois o psycopg é síncrono)
e recebem só o dict já lido.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from urllib.parse import parse_qs

from fastapi import HTTPException, Request

MAX_BODY = 8 * 1024
_URLENCODED = "application/x-www-form-urlencoded"
FormReader = Callable[[Request], Awaitable[dict[str, str]]]


def form_reader(max_num_fields: int, *, exigir_tipo: bool = False) -> FormReader:
    async def _read(request: Request) -> dict[str, str]:
        tipo = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if exigir_tipo and tipo != _URLENCODED:
            raise HTTPException(415, "Content-Type deve ser application/x-www-form-urlencoded")
        tamanho = request.headers.get("content-length", "")
        if tamanho.isdigit() and int(tamanho) > MAX_BODY:
            raise HTTPException(413, "Corpo grande demais")
        corpo = bytearray()
        async for pedaco in request.stream():  # sem Content-Length confiável, corta ao passar
            corpo += pedaco
            if len(corpo) > MAX_BODY:
                raise HTTPException(413, "Corpo grande demais")
        try:
            dados = parse_qs(corpo.decode("utf-8", "replace"), max_num_fields=max_num_fields)
        except ValueError as exc:  # mais campos que o limite
            raise HTTPException(422, "Formulário com campos demais") from exc
        return {k: v[0] for k, v in dados.items()}

    return _read


_form = form_reader(20, exigir_tipo=True)
