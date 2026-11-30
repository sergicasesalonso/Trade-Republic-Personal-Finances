"""API de Trade Republic falsa (sin red) con la misma forma que ``pytr.api.TradeRepublicApi``."""

import asyncio
import json
from collections import deque


class FakeTRError(ValueError):
    pass


class FakeApi:
    """Login v2 y websocket simulados.

    - ``timeline_pages``: lista de páginas ``{"items": [...], "cursors": {"after": ...}}``; la
      página i se sirve cuando se pide con el cursor de la i - 1 (la primera con ``after=None``).
    - ``responses``: respuestas por tipo de suscripción (``"cash"``, ``"compactPortfolioByType"``,
      ``("instrument", isin)``, ``("ticker", "ISIN.EXCHANGE")``).
    - ``silent``: suscripciones que nunca responden (para probar los tiempos de espera).
    """

    def __init__(self, valid_session=False, needs_code=False, statuses=("PENDING", "CONFIRMED"),
                 timeline_pages=None, responses=None, silent=(), resume_error=None):
        self.valid_session = valid_session
        self._needs_code = needs_code
        self._statuses = deque(statuses)
        self.resume_error = resume_error
        self.timeline_pages = timeline_pages or [{"items": [], "cursors": {}}]
        self.responses = responses or {}
        self.silent = set(silent)
        self.calls: list = []
        self.saved = 0
        self.closed = 0
        self.subscriptions: dict = {}
        self._queue: asyncio.Queue | None = None
        self._counter = 0
        self._ws = None

    # --- Login ---------------------------------------------------------------

    def resume_websession(self):
        self.calls.append("resume")
        if self.resume_error:
            raise self.resume_error
        return self.valid_session

    def initiate_weblogin(self):
        self.calls.append("initiate")
        return 120

    @property
    def weblogin_needs_authenticator(self):
        return self._needs_code

    def _get_weblogin_process(self):
        self.calls.append("process")
        status = self._statuses.popleft() if len(self._statuses) > 1 else self._statuses[0]
        if status == "GONE":
            raise ValueError("The login request expired. Please start again.")
        return {"status": status}

    def complete_weblogin(self, verify_code=None):
        self.calls.append(("complete", verify_code))
        if verify_code != "123456":
            raise ValueError("That authenticator code is not correct.")
        self.valid_session = True

    def save_websession(self):
        self.saved += 1

    # --- Websocket -----------------------------------------------------------

    async def close(self):
        self.closed += 1
        self._ws = None

    async def subscribe(self, payload):
        if self._queue is None:
            self._queue = asyncio.Queue()
            self._ws = object()
        self._counter += 1
        sub_id = str(self._counter)
        self.subscriptions[sub_id] = payload
        self.calls.append(("sub", json.loads(json.dumps(payload))))
        key = self._key(payload)
        if key not in self.silent:
            self._queue.put_nowait((sub_id, self._response(payload)))
        return sub_id

    async def unsubscribe(self, subscription_id):
        self.subscriptions.pop(subscription_id, None)

    async def recv(self):
        while True:
            sub_id, response = await self._queue.get()
            if sub_id not in self.subscriptions:
                continue
            if isinstance(response, Exception):
                # Como pytr.api.TradeRepublicError: se da de baja y dice qué suscripción falló.
                response.subscription_id = sub_id
                response.subscription = self.subscriptions.pop(sub_id)
                raise response
            return sub_id, self.subscriptions[sub_id], response

    @staticmethod
    def _key(payload):
        t = payload["type"]
        if t in ("instrument", "ticker"):
            return (t, payload["id"])
        return t

    def _response(self, payload):
        t = payload["type"]
        if t == "timelineTransactions":
            after = payload.get("after")
            if after is None:
                return self.timeline_pages[0]
            for i, page in enumerate(self.timeline_pages[:-1]):
                if page.get("cursors", {}).get("after") == after:
                    return self.timeline_pages[i + 1]
            return FakeTRError(f"cursor desconocido {after}")
        return self.responses.get(self._key(payload), FakeTRError(f"sin respuesta para {payload}"))

    async def timeline_transactions(self, after=None):
        return await self.subscribe({"type": "timelineTransactions", "after": after})

    async def compact_portfolio(self):
        return await self.subscribe({"type": "compactPortfolioByType", "secAccNo": "0000"})

    async def cash(self):
        return await self.subscribe({"type": "cash"})

    async def instrument_details(self, isin):
        return await self.subscribe({"type": "instrument", "id": isin})

    async def ticker(self, isin, exchange="LSX"):
        return await self.subscribe({"type": "ticker", "id": f"{isin}.{exchange}"})


def factory(api):
    """``api_factory`` para ``TRSession`` que siempre devuelve ``api``."""
    created = []

    def make(phone, pin, cookies_file, locale):
        created.append((phone, cookies_file, locale))
        return api

    make.created = created
    return make
