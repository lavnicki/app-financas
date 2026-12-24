"""Único módulo que fala com a Pluggy (HTTP, httpx). NF1, NF3, ADR-03.

Converte o JSON da Pluggy nos modelos neutros via `pluggy_mapping`. As mensagens de erro
nunca levam ids, valores, URLs ou descrições, e não encadeiam a exceção original (NF3).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from functools import partial
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit

import httpx

from finapp.providers.base import (
    ProviderAccount,
    ProviderBill,
    ProviderItem,
    ProviderLoan,
    ProviderTransaction,
)
from finapp.providers.pluggy_mapping import (
    Json,
    to_account,
    to_bill,
    to_item,
    to_loan,
    to_transaction,
)

TIMEOUT_S = 30.0
MAX_TENTATIVAS = 3
ESPERA_PADRAO_S = 1.0
ESPERA_MAX_S = 300.0
VALIDADE_API_KEY = dt.timedelta(minutes=100)
_FORMATO = "Pluggy: resposta fora do formato esperado"


class PluggyError(Exception):
    """Falha ao falar com a Pluggy. A mensagem não contém dados do usuário."""


# httpx/httpcore logam URL (conta, cursor) em INFO/DEBUG: só passam avisos (NF3).
for _nome in ("httpx", "httpcore"):
    logging.getLogger(_nome).addFilter(lambda r: r.levelno >= logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


def _converter[T](funcao: Callable[[], T]) -> T:
    """Roda a conversão; qualquer falha vira erro fixo, sem o valor recebido nem encadeamento."""
    with contextlib.suppress(Exception):
        return funcao()
    raise PluggyError(_FORMATO)


class PluggyProvider:
    """Implementa `DataProvider` sobre a API da Pluggy."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        base_url: str = "https://api.pluggy.ai",
        *,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = httpx.Client(base_url=base_url, timeout=TIMEOUT_S)
        self._sleep = sleep
        self._now = now
        self._api_key: str | None = None
        self._expira_em = dt.datetime.min.replace(tzinfo=dt.UTC)

    def close(self) -> None:
        """Fecha o pool de conexões."""
        self._http.close()

    def __enter__(self) -> PluggyProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _autenticar(self) -> str:
        agora = self._now()
        if self._api_key is None or agora >= self._expira_em:
            corpo = self._enviar(
                "POST",
                "/auth",
                json={"clientId": self._client_id, "clientSecret": self._client_secret},
                auth=False,
            )
            chave = _converter(lambda: corpo["apiKey"])
            if not isinstance(chave, str) or not chave:
                raise PluggyError(_FORMATO)
            self._api_key = chave
            self._expira_em = agora + VALIDADE_API_KEY
        return self._api_key

    def _enviar(
        self,
        metodo: str,
        url: str,
        *,
        auth: bool = True,
        vazio_ok: bool = False,
        nao_encontrado: str | None = None,
        **kwargs: Any,
    ) -> Json:
        headers = {"X-API-KEY": self._autenticar()} if auth else {}
        for tentativa in range(1, MAX_TENTATIVAS + 1):
            resp = None
            with contextlib.suppress(Exception):
                resp = self._http.request(metodo, url, headers=headers, **kwargs)
            if resp is None:
                raise PluggyError("Pluggy: falha de rede")
            if resp.status_code == 429:
                if tentativa == MAX_TENTATIVAS:
                    raise PluggyError("Pluggy: limite de requisições, tentativas esgotadas")
                self._sleep(_espera(resp.headers.get("Retry-After"), self._now()))
                continue
            if resp.status_code == 404 and nao_encontrado is not None:
                raise LookupError(nao_encontrado)
            if not 200 <= resp.status_code < 300:
                raise PluggyError("Pluggy: resposta HTTP sem sucesso")
            if vazio_ok and not resp.content:
                return {}
            corpo = _converter(resp.json)
            if not isinstance(corpo, dict):
                raise PluggyError(_FORMATO)
            return corpo
        raise AssertionError  # pragma: no cover

    def get_item(self, item_id: str) -> ProviderItem:
        corpo = self._enviar("GET", _caminho_item(item_id), nao_encontrado="item inexistente")
        return _converter(partial(to_item, corpo))

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        corpo = self._enviar("GET", "/accounts", params={"itemId": item_id})
        return _converter(partial(_lista, corpo, to_account))

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        corpo = self._enviar("GET", "/bills", params={"accountId": account_id})
        return _converter(partial(_lista, corpo, partial(_fatura, account_id)))

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        corpo = self._enviar("GET", "/loans", params={"itemId": item_id})
        return _converter(partial(_lista, corpo, to_loan))

    def create_connect_token(self, client_user_id: str) -> str:
        corpo = self._enviar(
            "POST", "/connect_token", json={"options": {"clientUserId": client_user_id}}
        )
        token = _converter(lambda: corpo["accessToken"])
        if not isinstance(token, str) or not token:
            raise PluggyError(_FORMATO)
        return token

    def delete_item(self, item_id: str) -> None:
        self._enviar("DELETE", _caminho_item(item_id), vazio_ok=True)

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        return self._transacoes(account_id, since, to_transaction)

    def raw_accounts(self, item_id: str) -> list[Json]:
        """Os métodos `raw_*` devolvem o JSON sem normalizar; só o `dump-shape` os usa (A-T8)."""
        return self._brutos("/accounts", {"itemId": item_id})

    def raw_transactions(self, account_id: str, since: dt.date) -> list[Json]:
        return self._transacoes(account_id, since, _registro)

    def raw_bills(self, account_id: str) -> list[Json]:
        return self._brutos("/bills", {"accountId": account_id})

    def raw_loans(self, item_id: str) -> list[Json]:
        return self._brutos("/loans", {"itemId": item_id})

    def _brutos(self, url: str, params: dict[str, str]) -> list[Json]:
        corpo = self._enviar("GET", url, params=params)
        return _converter(partial(_lista, corpo, _registro))

    def _transacoes[T](
        self, account_id: str, since: dt.date, converter: Callable[[Json], T]
    ) -> list[T]:
        """`GET /v2/transactions` com cursor: segue o `next` até `null` (ADR-03)."""
        url = "/v2/transactions"
        destino = f"{str(self._http.base_url).rstrip('/')}{url}"
        params: dict[str, str] | None = {"accountId": account_id, "dateFrom": since.isoformat()}
        saida: list[T] = []
        visitados: set[str] = set()
        while True:
            corpo = self._enviar("GET", url, params=params)
            txs, proxima, after = _converter(
                partial(_pagina, corpo, account_id, destino, converter)
            )
            saida.extend(txs)
            if proxima is None or after is None:
                return saida
            if after in visitados:
                raise PluggyError("Pluggy: cursor de paginação repetido")
            visitados.add(after)
            url, params = f"/v2/transactions{proxima}", None


def _caminho_item(item_id: str) -> str:
    """`/items/<id>`; id vazio, `.` ou `..` seriam normalizados pelo httpx para outra rota."""
    if item_id in ("", ".", ".."):
        raise PluggyError("Pluggy: id de item inválido")
    return f"/items/{quote(item_id, safe='')}"


def _espera(retry_after: str | None, agora: dt.datetime) -> float:
    """`Retry-After` em segundos inteiros ou data HTTP. Espera longa demais encerra."""
    valor = (retry_after or "").strip()
    segundos = ESPERA_PADRAO_S
    if valor.isascii() and valor.isdigit():
        segundos = float(valor)
    elif valor:
        with contextlib.suppress(TypeError, ValueError):
            data = parsedate_to_datetime(valor)
            if data.tzinfo is None:  # asctime não traz fuso: a RFC 9110 manda UTC
                data = data.replace(tzinfo=dt.UTC)
            segundos = max((data - agora).total_seconds(), 0.0)
    if segundos > ESPERA_MAX_S:
        raise PluggyError("Pluggy: limite de requisições, espera longa demais")
    return segundos


def _fatura(account_id: str, raw: Json) -> ProviderBill:
    return to_bill(raw, account_id)


def _lista[T](corpo: Json, converter: Callable[[Json], T]) -> list[T]:
    """Converte uma lista; `totalPages` > 1 é erro, não resultado parcial."""
    paginas = corpo.get("totalPages", 1)
    if isinstance(paginas, bool) or not isinstance(paginas, int) or paginas > 1:
        raise TypeError
    brutos = corpo["results"]
    if not isinstance(brutos, list):
        raise TypeError
    return [converter(r) for r in brutos]


def _registro(raw: Json) -> Json:
    if not isinstance(raw, dict):
        raise TypeError
    return raw


def _pagina[T](
    corpo: Json, account_id: str, destino: str, converter: Callable[[Json], T]
) -> tuple[list[T], str | None, str | None]:
    """Converte uma página; valida o `next` antes de qualquer nova chamada."""
    brutos = corpo["results"]
    if not isinstance(brutos, list):
        raise TypeError
    txs = [converter(r) for r in brutos]
    proxima = corpo["next"]
    if proxima is None:
        return txs, None, None
    if not isinstance(proxima, str) or not proxima.startswith("?"):
        raise TypeError
    httpx.URL(f"{destino}{proxima}")  # a URL do próximo pedido, não só a query: formato, não rede
    partes = urlsplit(proxima)
    if partes.scheme or partes.netloc or partes.path or partes.fragment:
        raise ValueError
    pares = parse_qsl(partes.query, keep_blank_values=True, strict_parsing=True)
    chaves = [k for k, _ in pares]
    if len(set(chaves)) != len(chaves):
        raise ValueError
    consulta = dict(pares)
    if consulta.get("accountId") != account_id or not consulta.get("after"):
        raise ValueError
    return txs, proxima, consulta["after"]
