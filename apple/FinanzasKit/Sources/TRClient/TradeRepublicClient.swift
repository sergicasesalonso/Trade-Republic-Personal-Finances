import FinanceCore
import Foundation

/// What the sync engine needs from Trade Republic. `TradeRepublicClient` is the
/// real implementation; tests provide fakes.
public protocol TradeRepublicService: Sendable {
    /// Resumes the saved session. `false` means a new login is needed.
    func resumeSession() async throws -> Bool
    /// Timeline transactions, newest first, fetched page by page while
    /// `cursors.after` is set, stopping early at the first page that has at least
    /// one id in `knownIDs` and no new money movement.
    func newTimelineEvents(knownIDs: Set<String>) async throws -> [JSONValue]
    /// Positions with name, quantity, average cost, price and value, plus cash.
    func portfolioSnapshot() async throws -> PortfolioSnapshot
}

/// One page of `timelineTransactions`.
public struct TimelinePage: Sendable, Hashable {
    public var items: [JSONValue]
    /// Cursor of the next (older) page; `nil` on the last one.
    public var after: String?

    public init(items: [JSONValue], after: String?) {
        self.items = items
        self.after = after
    }

    public init(response: JSONValue) {
        items = response["items"]?.arrayValue ?? []
        after = response["cursors"]?["after"]?.stringValue
    }
}

/// The Trade Republic client: web session, login and websocket API.
public final class TradeRepublicClient: TradeRepublicService {
    public let session: TRSession
    public let login: LoginService
    public let socket: TRSocket
    /// Safety limit for the timeline pagination.
    public let maxTimelinePages: Int
    /// Decides which timeline events are movements (the others never count as new).
    public let importer: EventImporter
    private let now: @Sendable () -> Date

    public init(
        configuration: TRConfiguration = TRConfiguration(),
        secureStore: any SecureStore = KeychainStore(),
        urlSession: URLSession = TRSession.makeURLSession(),
        makeTransport: @escaping WebSocketTransportFactory = { URLSessionWebSocketTransport() },
        maxTimelinePages: Int = 1000,
        importer: EventImporter = EventImporter(),
        now: @escaping @Sendable () -> Date = { Date() }
    ) {
        let session = TRSession(configuration: configuration, secureStore: secureStore, urlSession: urlSession, now: now)
        self.session = session
        login = LoginService(session: session, now: now)
        socket = TRSocket(configuration: configuration, headers: { await session.webSocketHeaders() }, makeTransport: makeTransport)
        self.maxTimelinePages = maxTimelinePages
        self.importer = importer
        self.now = now
    }

    // MARK: - Session

    public func resumeSession() async throws -> Bool {
        try await session.resume()
    }

    /// Closes the websocket and forgets the session cookies.
    public func logout() async throws {
        await socket.close()
        try await session.clearSession()
    }

    // MARK: - Timeline

    /// One page of timeline transactions (`after` = `nil` for the newest).
    public func timelineTransactions(after cursor: String?) async throws -> TimelinePage {
        let response = try await socket.request([
            "type": "timelineTransactions", "after": cursor.map(JSONValue.string) ?? .null,
        ])
        return TimelinePage(response: response)
    }

    public func newTimelineEvents(knownIDs: Set<String>) async throws -> [JSONValue] {
        var events: [JSONValue] = []
        var seen = Set<String>()
        var cursor: String?
        for _ in 0..<maxTimelinePages {
            let page = try await timelineTransactions(after: cursor)
            var hasKnown = false
            var hasNew = false
            for item in page.items {
                guard let id = item["id"]?.stringValue else { continue }
                if seen.insert(id).inserted { events.append(item) }
                if knownIDs.contains(id) {
                    hasKnown = true
                } else if importer.transaction(from: item) != nil {
                    hasNew = true
                }
            }
            if hasKnown && !hasNew { break }
            guard let next = page.after, next != cursor else { break }
            cursor = next
        }
        return events
    }

    // MARK: - Portfolio

    /// `compactPortfolioByType` for the securities account.
    public func compactPortfolio() async throws -> JSONValue {
        let account = try await session.securitiesAccount()
        return try await socket.request(["type": "compactPortfolioByType", "secAccNo": .string(account)])
    }

    public func cash() async throws -> JSONValue {
        try await socket.request(["type": "cash"])
    }

    /// Prices of `isin` on `exchange` (`last`, `bid`, `ask`).
    public func ticker(isin: String, exchange: String = "LSX") async throws -> JSONValue {
        try await socket.request(["type": "ticker", "id": .string("\(isin).\(exchange)")])
    }

    /// Instrument details (`shortName`, `exchangeIds`...).
    public func instrument(isin: String) async throws -> JSONValue {
        try await socket.request(["type": "instrument", "id": .string(isin)])
    }

    public func portfolioSnapshot() async throws -> PortfolioSnapshot {
        async let portfolioResponse = compactPortfolio()
        async let cashResponse = cash()
        let holdings = PortfolioAssembler.holdings(from: try await portfolioResponse)
        let (cashAmount, currency) = PortfolioAssembler.cash(from: try await cashResponse)

        let quotes = try await withThrowingTaskGroup(of: (String, PortfolioAssembler.Quote).self) { group in
            for holding in holdings {
                group.addTask { (holding.isin, try await self.quote(for: holding.isin)) }
            }
            var result: [String: PortfolioAssembler.Quote] = [:]
            for try await (isin, quote) in group { result[isin] = quote }
            return result
        }
        let positions = holdings.map { holding in
            let quote = quotes[holding.isin]
            return Position(
                isin: holding.isin, name: quote?.name ?? holding.isin, quantity: holding.quantity,
                averageCost: holding.averageCost, price: quote?.price)
        }
        return PortfolioSnapshot(takenAt: now(), positions: positions, cash: cashAmount, currency: currency)
    }

    /// Name and price of an instrument. Network failures leave them empty; an
    /// expired session is rethrown.
    private func quote(for isin: String) async throws -> PortfolioAssembler.Quote {
        do {
            let details = try await instrument(isin: isin)
            let name = details["shortName"]?.stringValue ?? details["name"]?.stringValue
            guard let exchange = details["exchangeIds"]?.arrayValue?.first?.stringValue else {
                return PortfolioAssembler.Quote(name: name, price: nil)
            }
            let ticker = try await ticker(isin: isin, exchange: exchange)
            let isBond = details["typeId"]?.stringValue?.lowercased() == "bond" || PortfolioAssembler.isBond(name: name ?? "")
            return PortfolioAssembler.Quote(name: name, price: PortfolioAssembler.price(from: ticker, isBond: isBond))
        } catch let error as TRClientError where error.requiresLogin {
            throw error
        } catch {
            return PortfolioAssembler.Quote(name: nil, price: nil)
        }
    }
}

/// Pure helpers that read portfolio payloads (pytr's `portfolio.py` and `tickers.py`).
public enum PortfolioAssembler {
    public struct Holding: Sendable, Hashable {
        public var isin: String
        public var quantity: Double
        public var averageCost: Double?
    }

    public struct Quote: Sendable, Hashable {
        public var name: String?
        public var price: Double?
    }

    /// Positions of `compactPortfolioByType` (`categories[].positions[]`), also
    /// accepting the old flat `positions[]` and `instrumentId` instead of `isin`.
    public static func holdings(from response: JSONValue) -> [Holding] {
        var raw: [JSONValue] = []
        for category in response["categories"]?.arrayValue ?? [] {
            raw += category["positions"]?.arrayValue ?? []
        }
        raw += response["positions"]?.arrayValue ?? []
        return raw.compactMap { position in
            guard let isin = (position["isin"] ?? position["instrumentId"])?.stringValue else { return nil }
            return Holding(
                isin: isin, quantity: position["netSize"]?.doubleValue ?? 0,
                averageCost: position["averageBuyIn"]?.doubleValue)
        }
    }

    /// Cash amount and currency from the `cash` answer (a list of accounts, or one object).
    public static func cash(from response: JSONValue) -> (amount: Double?, currency: String) {
        let account = response[0] ?? response
        return (account["amount"]?.doubleValue, account["currencyId"]?.stringValue ?? "EUR")
    }

    /// Last price of a ticker answer (numbers may come as strings). Bonds
    /// (`typeId` `bond`, or a name with a maturity like `Mar. 2030`) are quoted
    /// in percent and divided by 100.
    public static func price(from ticker: JSONValue, isBond: Bool) -> Double? {
        guard let price = ticker["last"]?["price"]?.doubleValue else { return nil }
        return isBond ? price / 100 : price
    }

    static func isBond(name: String) -> Bool {
        let pattern =
            "(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|January|February|March|April|May|June|July|August|September|October|November|December|Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember)\\.?\\s+20\\d{2}"
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else { return false }
        return regex.firstMatch(in: name, range: NSRange(name.startIndex..., in: name)) != nil
    }
}
