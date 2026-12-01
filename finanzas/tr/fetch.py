"""Descarga de movimientos y cartera por el websocket de Trade Republic.

Todas las funciones reciben la ``TradeRepublicApi`` de pytr (``TRSession.api``)
y ponen un tiempo de espera a cada respuesta.

Los elementos de ``timelineTransactions`` ya traen ``id``, ``timestamp``,
``title``, ``subtitle``, ``eventType``, ``status``, ``amount`` e ``icon``, así
que no hace falta pedir el detalle de cada movimiento (``timelineDetailV2``).
"""

import asyncio
import re
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ..importer import event_to_row, parse_timestamp

TIMEOUT = 20.0      # segundos por respuesta del websocket
MAX_PAGES = 1000    # tope de seguridad del paginado
# Días antes del movimiento guardado más reciente que se vuelven a leer siempre: un
# pago con tarjeta pendiente puede liquidarse por otro importe o anularse días después.
RECHECK_DAYS = 14

# pytr divide entre 100 el precio de los bonos (cotizan en % del nominal). Si Trade
# Republic no dice el tipo del instrumento, se reconoce el bono por el vencimiento
# en el nombre ("Bund Feb. 2032"); con tipo conocido no, porque hay ETF y fondos
# con fecha en el nombre ("iBonds Dec 2028").
_UNKNOWN_TYPES = {None, "", "unknown"}
_BOND_NAME = re.compile(
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|January|February|March|April|June|July|August|"
    r"September|October|November|December|Januar|Februar|März|Mai|Juni|Juli|Oktober|Dezember)\.?\s+20\d{2}",
    re.IGNORECASE,
)


class FetchError(RuntimeError):
    """Trade Republic ha respondido con un error o no ha respondido a tiempo."""


async def request(api, subscribe: Coroutine[Any, Any, str], timeout: float = TIMEOUT) -> Any:
    """Se suscribe, espera la respuesta de esa suscripción y se da de baja."""
    try:
        sub_id = await asyncio.wait_for(subscribe, timeout)
    except TimeoutError as e:
        raise FetchError("Trade Republic no responde (conexión).") from e
    try:
        return (await request_many_ids(api, [sub_id], timeout))[sub_id]
    finally:
        await _unsubscribe(api, sub_id)


async def _unsubscribe(api, sub_id: str) -> None:
    try:
        await asyncio.wait_for(api.unsubscribe(sub_id), 5)
    except Exception:  # noqa: BLE001 - darse de baja nunca debe romper la descarga
        pass


async def request_many_ids(api, sub_ids: list[str], timeout: float = TIMEOUT,
                           allow_missing: bool = False) -> dict[str, Any]:
    """Respuestas de varias suscripciones ya hechas. Las que no lleguen a tiempo
    faltan en el resultado si ``allow_missing``; si no, se lanza ``FetchError``."""
    pending, out = set(sub_ids), {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while pending:
        remaining = deadline - loop.time()
        try:
            if remaining <= 0:
                raise TimeoutError
            sub_id, subscription, payload = await asyncio.wait_for(api.recv(), remaining)
        except TimeoutError as e:
            if allow_missing:
                break
            raise FetchError("Trade Republic no ha respondido a tiempo.") from e
        except ValueError as e:  # TradeRepublicError: respuesta 'E' del websocket
            failed = getattr(e, "subscription_id", None)
            if allow_missing and failed in pending:
                pending.discard(failed)
                continue
            raise FetchError(f"Trade Republic ha devuelto un error: {getattr(e, 'error', e)}") from e
        if sub_id in pending:
            pending.discard(sub_id)
            out[sub_id] = payload
    return out


# --- Movimientos -----------------------------------------------------------

def _page_is_old(items: list[dict], known_ids: set[str]) -> bool:
    """Una página "vieja" no trae movimientos nuevos que importar y sí alguno conocido.

    Los eventos que no se importan (verificaciones de tarjeta, cancelados...) no
    están en la base, así que no cuentan como nuevos.
    """
    has_known = any(str(it.get("id")) in known_ids for it in items)
    has_new = any(str(it.get("id")) not in known_ids and event_to_row(it) is not None for it in items)
    return has_known and not has_new


def recheck_since(newest_known: str | None, days: int = RECHECK_DAYS) -> datetime | None:
    """Inicio de la ventana que se vuelve a leer: ``days`` antes del movimiento guardado más reciente."""
    if not newest_known:
        return None
    try:
        return datetime.fromisoformat(newest_known).astimezone() - timedelta(days=days)
    except ValueError:
        return None


def _page_reaches(items: list[dict], since: datetime | None) -> bool:
    """True si la página llega a movimientos anteriores a ``since`` (o no hay ventana)."""
    if since is None:
        return True
    stamps = []
    for it in items:
        try:
            stamps.append(parse_timestamp(it["timestamp"]))
        except (KeyError, TypeError, ValueError):
            continue
    return not stamps or min(stamps) < since


async def fetch_timeline(api, known_ids: set[str] | None = None, full: bool = False,
                         timeout: float = TIMEOUT, on_page: Callable[[int, int], None] | None = None,
                         max_pages: int = MAX_PAGES, since: datetime | None = None) -> list[dict]:
    """Movimientos del timeline (``timelineTransactions``), del más nuevo al más antiguo.

    Sin ``full`` se para en la primera página que cumpla las dos condiciones:

    - no trae nada nuevo que importar respecto a ``known_ids`` (y sí algo conocido), y
    - llega a movimientos anteriores a ``since`` (ver ``recheck_since``): así se
      vuelven a leer los conocidos de los últimos días.

    ``on_page(página, movimientos_hasta_ahora)`` informa del avance.
    """
    known_ids = known_ids or set()
    events: dict[str, dict] = {}
    after = None
    for page in range(1, max_pages + 1):
        payload = await request(api, api.timeline_transactions(after), timeout)
        items = payload.get("items") or []
        for item in items:
            events.setdefault(str(item.get("id")), item)
        if on_page:
            on_page(page, len(events))
        after = (payload.get("cursors") or {}).get("after")
        if not items or after is None:
            break
        if not full and _page_is_old(items, known_ids) and _page_reaches(items, since):
            break
    return list(events.values())


# --- Cartera ---------------------------------------------------------------

def _num(value) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class Portfolio:
    positions: list[dict] = field(default_factory=list)  # isin, name, quantity, price, avg_cost, net_value
    cash: float | None = None
    currency: str = "EUR"
    missing_prices: list[str] = field(default_factory=list)  # ISIN sin cotización

    @property
    def invested(self) -> float:
        return sum(p["net_value"] or 0.0 for p in self.positions)


def _flatten_positions(compact: dict) -> list[dict]:
    """``compactPortfolioByType`` agrupa las posiciones en ``categories[].positions``."""
    out = []
    for category in compact.get("categories") or []:
        for pos in category.get("positions") or []:
            isin = pos.get("isin") or pos.get("instrumentId")
            if isin:
                out.append({**pos, "isin": isin})
    if not out:  # formato antiguo (compactPortfolio): {"positions": [...]}
        for pos in compact.get("positions") or []:
            isin = pos.get("isin") or pos.get("instrumentId")
            if isin:
                out.append({**pos, "isin": isin})
    return out


def _cash_total(cash) -> tuple[float | None, str]:
    """``cash`` es una lista de cuentas ``{"currencyId": "EUR", "amount": 123.4, ...}``."""
    if isinstance(cash, dict):
        cash = [cash]
    accounts = [c for c in cash or [] if isinstance(c, dict)]
    if not accounts:
        return None, "EUR"
    currency = accounts[0].get("currencyId") or "EUR"
    amounts = [_num(c.get("amount")) for c in accounts if (c.get("currencyId") or currency) == currency]
    amounts = [a for a in amounts if a is not None]
    return (sum(amounts) if amounts else None), currency


def _is_bond(type_id: str | None, name: str) -> bool:
    if type_id in _UNKNOWN_TYPES:
        return bool(_BOND_NAME.search(name or ""))
    return type_id == "bond"


async def fetch_portfolio(api, timeout: float = TIMEOUT) -> Portfolio:
    """Posiciones (con nombre y precio actual) y efectivo, como datos estructurados."""
    compact = await request(api, api.compact_portfolio(), timeout)
    cash_payload = await request(api, api.cash(), timeout)
    cash, currency = _cash_total(cash_payload)
    raw = _flatten_positions(compact or {})

    # Nombres y mercados, todos a la vez.
    details_ids = {await api.instrument_details(p["isin"]): p for p in raw}
    try:
        details = await request_many_ids(api, list(details_ids), timeout, allow_missing=True)
    finally:
        for sub_id in details_ids:
            await _unsubscribe(api, sub_id)
    for sub_id, pos in details_ids.items():
        info = details.get(sub_id) or {}
        pos["_name"] = info.get("shortName") or info.get("name") or pos["isin"]
        pos["_exchanges"] = info.get("exchangeIds") or []
        pos["_type"] = info.get("typeId")

    # Precio actual en el primer mercado disponible.
    ticker_ids = {}
    for pos in raw:
        if pos["_exchanges"]:
            ticker_ids[await api.ticker(pos["isin"], exchange=pos["_exchanges"][0])] = pos
    try:
        tickers = await request_many_ids(api, list(ticker_ids), timeout, allow_missing=True)
    finally:
        for sub_id in ticker_ids:
            await _unsubscribe(api, sub_id)
    for sub_id, pos in ticker_ids.items():
        price = _num(((tickers.get(sub_id) or {}).get("last") or {}).get("price"))
        if price is not None and _is_bond(pos["_type"], pos["_name"]):
            price /= 100
        pos["_price"] = price

    out = Portfolio(cash=cash, currency=currency)
    for pos in raw:
        quantity = _num(pos.get("netSize"))
        price = pos.get("_price")
        if price is None:
            out.missing_prices.append(pos["isin"])
        out.positions.append({
            "isin": pos["isin"],
            "name": pos["_name"],
            "quantity": quantity,
            "price": price,
            "avg_cost": _num(pos.get("averageBuyIn")),
            "net_value": round(price * quantity, 2) if price is not None and quantity is not None else None,
        })
    out.positions.sort(key=lambda p: p["net_value"] or 0.0, reverse=True)
    return out


async def close(api) -> None:
    try:
        await asyncio.wait_for(api.close(), 5)
    except Exception:  # noqa: BLE001
        pass
