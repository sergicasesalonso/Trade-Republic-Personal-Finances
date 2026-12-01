import asyncio

import pytest
from fake_tr import FakeApi

from finanzas.tr import fetch


def _item(i, event_type="CARD_TRANSACTION", amount=-5.0, status="EXECUTED", day="2024-06-01"):
    return {"id": f"e{i}", "timestamp": f"{day}T12:00:00.000+0000", "title": f"Comercio {i}",
            "subtitle": None, "eventType": event_type, "status": status, "icon": "logos/merchant-fallback-other/v2",
            "amount": {"value": amount, "currency": "EUR", "fractionDigits": 2}}


def _pages(*pages):
    """Páginas con cursores encadenados; la última sin cursor."""
    out = []
    for n, items in enumerate(pages, start=1):
        out.append({"items": items, "cursors": {"after": f"c{n}"} if n < len(pages) else {}})
    return out


PAGES = _pages([_item(9), _item(8), _item(7)], [_item(6), _item(5), _item(4)], [_item(3), _item(2), _item(1)])


def _timeline_subs(api):
    return [c[1]["after"] for c in api.calls if isinstance(c, tuple) and c[1]["type"] == "timelineTransactions"]


def test_incremental_paging_stops_at_first_page_with_only_known_ids():
    api = FakeApi(timeline_pages=PAGES)
    known = {"e6", "e5", "e4", "e3", "e2", "e1"}
    events = asyncio.run(fetch.fetch_timeline(api, known))
    assert _timeline_subs(api) == [None, "c1"]
    assert {e["id"] for e in events} == {"e9", "e8", "e7", "e6", "e5", "e4"}
    assert api.subscriptions == {}  # se da de baja de cada página


def test_incremental_paging_ignores_unimportable_events():
    pages = _pages([_item(9)],
                   [_item(8, "CARD_VERIFICATION", 0.0), _item(7, status="CANCELED"), _item(6)],
                   [_item(5)])
    api = FakeApi(timeline_pages=pages)
    asyncio.run(fetch.fetch_timeline(api, {"e6", "e5"}))
    assert _timeline_subs(api) == [None, "c1"]


def test_page_with_only_skipped_events_does_not_stop_paging():
    pages = _pages([_item(9, "CARD_VERIFICATION", 0.0)], [_item(8)])
    api = FakeApi(timeline_pages=pages)
    events = asyncio.run(fetch.fetch_timeline(api, {"e1"}))
    assert {e["id"] for e in events} == {"e9", "e8"}


def test_incremental_paging_rereads_the_recent_window():
    # Lo más reciente guardado es del 30 de junio: se vuelve a leer hasta el 16 de junio.
    since = fetch.recheck_since("2024-06-30T14:00:00+02:00")
    assert since == fetch.recheck_since("2024-06-16T14:00:00+02:00", days=0)
    pages = _pages([_item(9, day="2024-06-30"), _item(8, day="2024-06-25")],
                   [_item(7, day="2024-06-20"), _item(6, day="2024-06-17")],   # conocidos, dentro de la ventana
                   [_item(5, day="2024-06-16"), _item(4, day="2024-06-10")],   # llega a antes del 16: se para
                   [_item(3, day="2024-06-01")])
    known = {f"e{i}" for i in range(3, 10)}
    api = FakeApi(timeline_pages=pages)
    events = asyncio.run(fetch.fetch_timeline(api, known, since=since))
    assert _timeline_subs(api) == [None, "c1", "c2"]
    assert {e["id"] for e in events} == {f"e{i}" for i in range(4, 10)}


def test_recent_window_needs_the_old_stop_rule_too():
    # Una página que ya llega a antes de la ventana pero trae algo nuevo no para.
    since = fetch.recheck_since("2024-06-30T12:00:00+00:00")
    pages = _pages([_item(9, day="2024-06-30"), _item(8, day="2024-06-01")],
                   [_item(7, day="2024-05-20")],
                   [_item(6, day="2024-05-10")])
    api = FakeApi(timeline_pages=pages)
    asyncio.run(fetch.fetch_timeline(api, {"e9", "e7", "e6"}, since=since))
    assert _timeline_subs(api) == [None, "c1"]
    assert fetch.recheck_since(None) is None and fetch.recheck_since("no es una fecha") is None


def test_full_sync_reads_every_page():
    api = FakeApi(timeline_pages=PAGES)
    pages_seen = []
    events = asyncio.run(fetch.fetch_timeline(api, {f"e{i}" for i in range(1, 10)}, full=True,
                                              on_page=lambda p, n: pages_seen.append((p, n))))
    assert _timeline_subs(api) == [None, "c1", "c2"]
    assert len(events) == 9 and pages_seen[-1] == (3, 9)


def test_timeline_timeout_raises_fetch_error():
    api = FakeApi(silent={"timelineTransactions"})
    with pytest.raises(fetch.FetchError):
        asyncio.run(fetch.fetch_timeline(api, timeout=0.05))


def test_timeline_error_response_raises_fetch_error():
    # La segunda página (cursor "c1") no existe: el websocket responde con un error.
    api = FakeApi(timeline_pages=[{"items": [_item(2)], "cursors": {"after": "c1"}}])
    with pytest.raises(fetch.FetchError):
        asyncio.run(fetch.fetch_timeline(api, full=True))


PORTFOLIO_RESPONSES = {
    "compactPortfolioByType": {"categories": [
        {"categoryType": "stocksAndETFs", "positions": [
            {"isin": "IE00B4L5Y983", "netSize": "10.5", "averageBuyIn": "80.00"},
            {"isin": "US0378331005", "netSize": "2", "averageBuyIn": "150"},
        ]},
        {"categoryType": "bonds", "positions": [
            {"isin": "DE0001102580", "netSize": "1000", "averageBuyIn": "0.97"},
        ]},
        {"categoryType": "crypto", "positions": [
            {"instrumentId": "XF000BTC0017", "netSize": "0.01", "averageBuyIn": "40000"},
        ]},
    ]},
    "cash": [{"accountNumber": "x", "currencyId": "EUR", "amount": 1234.56}],
    ("instrument", "IE00B4L5Y983"): {"shortName": "MSCI World", "exchangeIds": ["LSX", "TDG"], "typeId": "fund"},
    ("instrument", "US0378331005"): {"shortName": "Apple", "exchangeIds": ["LSX"], "typeId": "stock"},
    ("instrument", "DE0001102580"): {"shortName": "Bund Feb. 2032", "exchangeIds": ["LSX"], "typeId": "bond"},
    ("instrument", "XF000BTC0017"): {"shortName": "Bitcoin", "exchangeIds": ["BHS"], "typeId": "crypto"},
    ("ticker", "IE00B4L5Y983.LSX"): {"last": {"price": "100.0", "time": 0}, "bid": {"price": "99.9"}},
    ("ticker", "DE0001102580.LSX"): {"last": {"price": 98.5}},
    ("ticker", "XF000BTC0017.BHS"): {"last": {"price": "60000"}},
}


def test_portfolio_is_assembled_from_structured_data():
    api = FakeApi(responses=PORTFOLIO_RESPONSES, silent={("ticker", "US0378331005.LSX")})
    p = asyncio.run(fetch.fetch_portfolio(api, timeout=0.2))

    assert p.cash == 1234.56 and p.currency == "EUR"
    by_isin = {x["isin"]: x for x in p.positions}
    assert by_isin["IE00B4L5Y983"] == {"isin": "IE00B4L5Y983", "name": "MSCI World", "quantity": 10.5,
                                       "price": 100.0, "avg_cost": 80.0, "net_value": 1050.0}
    assert by_isin["DE0001102580"]["price"] == pytest.approx(0.985)       # bono: % del nominal
    assert by_isin["XF000BTC0017"]["net_value"] == 600.0
    assert by_isin["US0378331005"]["price"] is None                        # sin cotización a tiempo
    assert by_isin["US0378331005"]["net_value"] is None
    assert p.missing_prices == ["US0378331005"]
    assert p.invested == pytest.approx(1050 + 985 + 600)
    assert [x["isin"] for x in p.positions][0] == "IE00B4L5Y983"           # ordenado por valor
    assert api.subscriptions == {}


def test_empty_portfolio():
    api = FakeApi(responses={"compactPortfolioByType": {"categories": []}, "cash": []})
    p = asyncio.run(fetch.fetch_portfolio(api))
    assert p.positions == [] and p.cash is None


def test_dated_fund_names_are_not_bonds():
    responses = {
        "compactPortfolioByType": {"categories": [{"positions": [
            {"isin": "IE000ETF2028", "netSize": "10", "averageBuyIn": "5"},
            {"isin": "XS0000BOND01", "netSize": "1000", "averageBuyIn": "0.99"},
        ]}]},
        "cash": [],
        ("instrument", "IE000ETF2028"): {"shortName": "iBonds Dec 2028 EUR Corp", "exchangeIds": ["LSX"],
                                         "typeId": "fund"},
        ("instrument", "XS0000BOND01"): {"shortName": "Bono Mar. 2030", "exchangeIds": ["LSX"]},  # sin tipo
        ("ticker", "IE000ETF2028.LSX"): {"last": {"price": "5.20"}},
        ("ticker", "XS0000BOND01.LSX"): {"last": {"price": "99.0"}},
    }
    p = asyncio.run(fetch.fetch_portfolio(FakeApi(responses=responses), timeout=0.2))
    by_isin = {x["isin"]: x for x in p.positions}
    assert by_isin["IE000ETF2028"]["price"] == pytest.approx(5.20)
    assert by_isin["XS0000BOND01"]["price"] == pytest.approx(0.99)
