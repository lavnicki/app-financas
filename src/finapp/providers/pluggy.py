"""Único módulo que fala com a Pluggy (HTTP, httpx). NF1, NF3, ADR-03.

Converte o JSON da Pluggy nos modelos neutros via `pluggy_mapping`. As mensagens de erro
nunca levam ids, valores ou descrições (NF3).
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from functools import partial
from typing import Any
from urllib.parse import urlsplit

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
ESPERA_MAX_S = 60.0
# A `apiKey` da Pluggy dura 2 h; renova com folga.
VALIDADE_API_KEY_S = 100 * 60


class PluggyError(Exception):
    """Falha ao falar com a Pluggy. A mensagem não contém dados do usuário."""


class _SemLogDaPluggy(logging.Filter):
    """O httpx loga a URL completa (conta, cursor) em INFO: descarta o que for da Pluggy (NF3)."""

    def __init__(self) -> None:
        super().__init__()
        self.hosts: set[str] = set()

    def filter(self, record: logging.LogRecord) -> bool:
        mensagem = record.getMessage()
        return not any(host in mensagem for host in self.hosts)


_FILTRO_LOG = _SemLogDaPluggy()
logging.getLogger("httpx").addFilter(_FILTRO_LOG)


def _converter[T](funcao: Callable[[], T]) -> T:
    """Roda a conversão; qualquer falha vira erro fixo, sem o valor recebido nem encadeamento."""
    try:
        return funcao()
    except Exception:
        falhou = True
    assert falhou
    raise PluggyError("Pluggy: resposta fora do formato esperado")


class PluggyProvider:
    """Implementa `DataProvider` sobre a API da Pluggy."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        base_url: str = "https://api.pluggy.ai",
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        agora: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = client or httpx.Client(base_url=base_url, timeout=TIMEOUT_S)
        self._sleep = sleep
        self._clock = clock
        self._agora = agora
        _FILTRO_LOG.hosts.add(httpx.URL(base_url).host)
        self._api_key: str | None = None
        self._expira_em = 0.0

    # --- HTTP ---------------------------------------------------------------

    def _autenticar(self) -> str:
        agora = self._clock()
        if self._api_key is None or agora >= self._expira_em:
            corpo = self._enviar(
                "POST",
                "/auth",
                json={"clientId": self._client_id, "clientSecret": self._client_secret},
                auth=False,
            )
            chave = corpo.get("apiKey") if isinstance(corpo, dict) else None
            if not isinstance(chave, str):
                raise PluggyError("Pluggy: resposta de autenticação sem apiKey")
            self._api_key = chave
            self._expira_em = agora + VALIDADE_API_KEY_S
        return self._api_key

    def _enviar(self, metodo: str, url: str, *, auth: bool = True, **kwargs: Any) -> Any:
        headers = {"X-API-KEY": self._autenticar()} if auth else {}
        for tentativa in range(1, MAX_TENTATIVAS + 1):
            try:
                resp = self._http.request(metodo, url, headers=headers, **kwargs)
            except httpx.HTTPError as exc:
                raise PluggyError(f"Pluggy: falha de rede ({type(exc).__name__})") from None
            if resp.status_code == 429 and tentativa < MAX_TENTATIVAS:
                self._sleep(_espera(resp.headers.get("Retry-After"), self._agora()))
                continue
            if resp.status_code >= 400:
                raise PluggyError(f"Pluggy: {metodo} respondeu HTTP {resp.status_code}")
            return _converter(resp.json) if resp.content else None
        raise PluggyError("Pluggy: tentativas esgotadas")  # pragma: no cover

    def _resultados(self, url: str, params: dict[str, str]) -> list[Json]:
        corpo = self._enviar("GET", url, params=params)
        return _converter(lambda: list[Json](corpo["results"]))

    # --- DataProvider -------------------------------------------------------

    def get_item(self, item_id: str) -> ProviderItem:
        corpo = self._enviar("GET", f"/items/{item_id}")
        return _converter(lambda: to_item(corpo))

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        brutos = self._resultados("/accounts", {"itemId": item_id})
        return _converter(lambda: [to_account(r) for r in brutos])

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        """`GET /v2/transactions` com cursor: segue o `next` até `null` (ADR-03)."""
        url = "/v2/transactions"
        params: dict[str, str] | None = {"accountId": account_id, "dateFrom": since.isoformat()}
        saida: list[ProviderTransaction] = []
        while True:
            if params is not None:
                corpo = self._enviar("GET", url, params=params)
            else:
                corpo = self._enviar("GET", url)
            txs, proxima = _converter(partial(_pagina, corpo))
            saida.extend(txs)
            if not proxima:
                return saida
            # Só a query do `next` é usada: o host é sempre o configurado.
            url = f"/v2/transactions?{_query(proxima)}"
            params = None

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        brutos = self._resultados("/bills", {"accountId": account_id})
        return _converter(lambda: [to_bill(r, account_id) for r in brutos])

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        brutos = self._resultados("/loans", {"itemId": item_id})
        return _converter(lambda: [to_loan(r) for r in brutos])

    def create_connect_token(self, client_user_id: str) -> str:
        corpo = self._enviar("POST", "/connect_token", json={"clientUserId": client_user_id})
        token = corpo.get("accessToken") if isinstance(corpo, dict) else None
        if not isinstance(token, str):
            raise PluggyError("Pluggy: resposta sem accessToken")
        return token

    def delete_item(self, item_id: str) -> None:
        self._enviar("DELETE", f"/items/{item_id}")


def _espera(retry_after: str | None, agora: dt.datetime) -> float:
    """`Retry-After` em segundos ou data HTTP. Espera longa demais encerra a operação."""
    segundos = ESPERA_PADRAO_S
    if retry_after is not None:
        try:
            segundos = float(retry_after)
        except ValueError:
            try:
                segundos = (parsedate_to_datetime(retry_after) - agora).total_seconds()
            except (TypeError, ValueError):
                segundos = ESPERA_PADRAO_S
    if segundos > ESPERA_MAX_S:
        raise PluggyError("Pluggy: limite de requisições, espera longa demais")
    return max(segundos, 0.0)


def _pagina(corpo: Json) -> tuple[list[ProviderTransaction], str | None]:
    return [to_transaction(r) for r in corpo["results"]], corpo.get("next")


def _query(proxima: str) -> str:
    """Extrai a query do `next`, que pode vir como URL, `?query` ou só a query."""
    partes = urlsplit(proxima)
    return partes.query or partes.path
