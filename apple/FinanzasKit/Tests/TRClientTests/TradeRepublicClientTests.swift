import FinanceCore
import Foundation
import Testing

@testable import TRClient

@Suite("TradeRepublicClient")
struct TradeRepublicClientTests {
    static func event(_ id: String, type: String = "CARD_SUCCESSFUL_TRANSACTION") -> JSONValue {
        [
            "id": .string(id), "timestamp": "2024-05-03T12:00:00.000+0000", "title": "Mercadona",
            "eventType": .string(type), "amount": ["value": -10, "currency": "EUR"],
        ]
    }

    func makeClient(_ http: MockServer, _ socket: FakeTRServer) -> TradeRepublicClient {
        TradeRepublicClient(
            configuration: http.configuration, secureStore: InMemorySecureStore(), urlSession: http.urlSession,
            makeTransport: socket.factory)
    }

    @Test("timeline pagination stops at the first page with a known id and no new movement")
    func pagination() async throws {
        let pages: [String: JSONValue] = [
            "": ["items": [Self.event("n3"), Self.event("n2")], "cursors": ["after": "c1"]],
            "c1": ["items": [Self.event("n1"), Self.event("k1")], "cursors": ["after": "c2"]],
            "c2": ["items": [Self.event("k0"), Self.event("v1", type: "CARD_VERIFICATION")], "cursors": ["after": "c3"]],
            "c3": ["items": [Self.event("old")], "cursors": [:]],
        ]
        let socket = FakeTRServer { id, payload, transport, _ in
            guard payload["type"] == "timelineTransactions" else { return }
            let page = pages[payload["after"]?.stringValue ?? ""] ?? ["items": []]
            transport.push("\(id) A \((try? page.jsonString()) ?? "{}")")
        }
        let client = makeClient(MockServer(), socket)
        let events = try await client.newTimelineEvents(knownIDs: ["k1", "k0"])
        #expect(events.compactMap { $0["id"]?.stringValue } == ["n3", "n2", "n1", "k1", "k0", "v1"])
        #expect(socket.subscriptions.map { $0["after"] ?? "missing" } == [.null, "c1", "c2"])
        await client.socket.close()
    }

    @Test("a first page of non-movements without known ids does not stop the download")
    func nonMovementsDoNotStop() async throws {
        let pages: [String: JSONValue] = [
            "": ["items": [Self.event("v1", type: "CARD_VERIFICATION")], "cursors": ["after": "c1"]],
            "c1": ["items": [Self.event("n1")], "cursors": ["after": nil]],
        ]
        let socket = FakeTRServer { id, payload, transport, _ in
            let page = pages[payload["after"]?.stringValue ?? ""] ?? ["items": []]
            transport.push("\(id) A \((try? page.jsonString()) ?? "{}")")
        }
        let client = makeClient(MockServer(), socket)
        let events = try await client.newTimelineEvents(knownIDs: ["old"])
        #expect(events.compactMap { $0["id"]?.stringValue } == ["v1", "n1"])
        await client.socket.close()
    }

    @Test("the timeline ends when there is no next cursor")
    func lastPage() async throws {
        let socket = FakeTRServer { id, _, transport, _ in
            transport.push("\(id) A {\"items\":[{\"id\":\"a\"}],\"cursors\":{}}")
        }
        let client = makeClient(MockServer(), socket)
        let events = try await client.newTimelineEvents(knownIDs: [])
        #expect(events.count == 1)
        #expect(socket.subscriptions.count == 1)
        await client.socket.close()
    }

    @Test("portfolio snapshot: positions, prices, bonds and cash")
    func snapshot() async throws {
        let http = MockServer()
        http.on("GET /api/v1/auth/web/session", json: [:])
        http.on("GET /api/v2/auth/account", json: ["securitiesAccountNumber": "SA-1"])
        let answers: [String: JSONValue] = [
            "compactPortfolioByType": [
                "categories": [
                    ["positions": [["isin": "IE00TEST0001", "netSize": "2.5", "averageBuyIn": "100.0"]]],
                    ["positions": [["isin": "DE00TEST0002", "netSize": 10, "averageBuyIn": 95]]],
                    ["positions": [["isin": "US00NOPRICE", "netSize": "1", "averageBuyIn": "5"]]],
                ]
            ],
            "cash": [["currencyId": "EUR", "amount": 1234.5]],
            "instrument:IE00TEST0001": ["shortName": "MSCI World", "exchangeIds": ["LSX", "TDG"]],
            "instrument:DE00TEST0002": ["shortName": "Bund 2030", "exchangeIds": ["LSX"], "typeId": "bond"],
            "instrument:US00NOPRICE": ["shortName": "Sin precio", "exchangeIds": []],
            "ticker:IE00TEST0001.LSX": ["last": ["price": "110.004"]],
            "ticker:DE00TEST0002.LSX": ["last": ["price": 99.5]],
        ]
        let socket = FakeTRServer { id, payload, transport, _ in
            let type = payload["type"]?.stringValue ?? ""
            let key = payload["id"].flatMap(\.stringValue).map { "\(type):\($0)" } ?? type
            guard let answer = answers[key] else { return }
            transport.push("\(id) A \((try? answer.jsonString()) ?? "{}")")
        }
        let client = makeClient(http, socket)
        let snapshot = try await client.portfolioSnapshot()

        #expect(snapshot.cash == 1234.5)
        #expect(snapshot.currency == "EUR")
        let byISIN = Dictionary(uniqueKeysWithValues: snapshot.positions.map { ($0.isin, $0) })
        let world = try #require(byISIN["IE00TEST0001"])
        #expect(world.name == "MSCI World")
        #expect(world.quantity == 2.5)
        #expect(world.averageCost == 100)
        #expect(world.price == 110.004)
        #expect(abs((world.value ?? 0) - 275.01) < 1e-9)
        let bond = try #require(byISIN["DE00TEST0002"])
        #expect(abs((bond.price ?? 0) - 0.995) < 1e-12)
        #expect(abs((bond.value ?? 0) - 9.95) < 1e-9)
        let unpriced = try #require(byISIN["US00NOPRICE"])
        #expect(unpriced.price == nil && unpriced.value == nil)
        #expect(abs(snapshot.invested - 284.96) < 1e-9)
        #expect(socket.subscriptions.contains(["type": "compactPortfolioByType", "secAccNo": "SA-1"]))
        await client.socket.close()
    }

    @Test("pure portfolio helpers")
    func assembler() {
        #expect(PortfolioAssembler.isBond(name: "Spain Jul. 2032"))
        #expect(PortfolioAssembler.isBond(name: "Bund März 2031"))
        #expect(!PortfolioAssembler.isBond(name: "Apple"))
        let cash = PortfolioAssembler.cash(from: ["amount": "12.5", "currencyId": "USD"])
        #expect(cash.amount == 12.5)
        #expect(cash.currency == "USD")
        let old: JSONValue = ["positions": [["instrumentId": "X1", "netSize": "3"]]]
        #expect(PortfolioAssembler.holdings(from: old) == [PortfolioAssembler.Holding(isin: "X1", quantity: 3, averageCost: nil)])
    }
}
