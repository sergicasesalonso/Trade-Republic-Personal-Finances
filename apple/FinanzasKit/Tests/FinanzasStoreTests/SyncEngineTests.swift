import FinanceCore
import Foundation
import Testing
import TRClient

@testable import FinanzasStore

/// A scripted Trade Republic: a timeline (newest first) served in pages of 2.
final class FakeTradeRepublic: TradeRepublicService, @unchecked Sendable {
    private let lock = NSLock()
    private var timeline: [JSONValue]
    private var sessionValid: Bool
    private var timelineError: (any Error)?
    private var portfolioError: (any Error)?
    private var knownIDsSeen: [Set<String>] = []
    private var pagesServed = 0

    init(timeline: [JSONValue], sessionValid: Bool = true) {
        self.timeline = timeline
        self.sessionValid = sessionValid
    }

    var pages: Int { lock.withLock { pagesServed } }
    var knownIDsRequests: [Set<String>] { lock.withLock { knownIDsSeen } }

    func set(timeline: [JSONValue]) { lock.withLock { self.timeline = timeline } }
    func set(sessionValid: Bool) { lock.withLock { self.sessionValid = sessionValid } }
    func failTimeline(_ error: (any Error)?) { lock.withLock { timelineError = error } }
    func failPortfolio(_ error: (any Error)?) { lock.withLock { portfolioError = error } }

    func resumeSession() async throws -> Bool { lock.withLock { sessionValid } }

    func newTimelineEvents(knownIDs: Set<String>) async throws -> [JSONValue] {
        let (events, error) = lock.withLock { () -> ([JSONValue], (any Error)?) in
            knownIDsSeen.append(knownIDs)
            return (timeline, timelineError)
        }
        if let error { throw error }
        // Same stopping rule as TradeRepublicClient, over pages of 2 items.
        let importer = EventImporter()
        var result: [JSONValue] = []
        var index = 0
        while index < events.count {
            let page = Array(events[index..<min(index + 2, events.count)])
            lock.withLock { pagesServed += 1 }
            result += page
            let ids = page.map { $0["id"]?.stringValue ?? "" }
            let hasKnown = ids.contains { knownIDs.contains($0) }
            let hasNew = page.contains { !knownIDs.contains($0["id"]?.stringValue ?? "") && importer.transaction(from: $0) != nil }
            if hasKnown && !hasNew { break }
            index += 2
        }
        return result
    }

    func portfolioSnapshot() async throws -> PortfolioSnapshot {
        if let error = lock.withLock({ portfolioError }) { throw error }
        return PortfolioSnapshot(
            takenAt: ISOTimestamp.parse("2024-06-10T09:00:00Z")!,
            positions: [Position(isin: "IE00TEST0001", name: "MSCI World", quantity: 2, averageCost: 90, price: 100)],
            cash: 321)
    }
}

func event(_ id: String, _ timestamp: String, _ title: String, _ amount: Double, type: String = "CARD_SUCCESSFUL_TRANSACTION")
    -> JSONValue
{
    [
        "id": .string(id), "timestamp": .string(timestamp), "title": .string(title), "subtitle": nil,
        "eventType": .string(type), "amount": ["value": .number(amount), "currency": "EUR"], "status": "EXECUTED",
    ]
}

@Suite("SyncEngine", .serialized)
struct SyncEngineTests {
    let utc = TimeZone(identifier: "UTC")!

    var timeline: [JSONValue] {
        [
            event("e5", "2024-06-10T10:00:00.000+0000", "Glovo", -20),
            event("e4", "2024-06-09T10:00:00.000+0000", "Mercadona", -45.5),
            event("e3", "2024-06-08T10:00:00.000+0000", "Verificación", -1, type: "CARD_VERIFICATION"),
            event("e2", "2024-06-01T10:00:00.000+0000", "Empresa SL", 2000, type: "INCOMING_TRANSFER"),
            event("e1", "2024-05-01T10:00:00.000+0000", "Alquiler", -700, type: "OUTGOING_TRANSFER"),
        ]
    }

    @Test("end to end: import, categorize, portfolio, log; then an incremental sync")
    func endToEnd() async throws {
        let repo = try makeRepository()
        let tr = FakeTradeRepublic(timeline: timeline)
        let engine = SyncEngine(client: tr, repository: repo, importer: EventImporter(timeZone: utc))

        guard case .ok(let new, let updated) = await engine.sync() else {
            Issue.record("first sync should succeed")
            return
        }
        #expect(new == 4)
        #expect(updated == 0)
        let categories = Dictionary(uniqueKeysWithValues: try await repo.transactions().map { ($0.id, $0.category) })
        #expect(categories == [
            "e5": "Restaurantes y bares", "e4": "Supermercado", "e2": "Nómina e ingresos", "e1": "Vivienda",
        ])
        #expect(try await repo.positions().first?.value == 200)
        #expect(try await repo.snapshots().first?.cash == 321)

        let plan = try await repo.dailyPlan(month: YearMonth(iso: "2024-06")!, today: CalendarDay(iso: "2024-06-10")!)
        #expect(plan.fixedExpected == 700)
        #expect(plan.spent == 65.5)

        #expect(tr.pages == 3)

        // A new movement arrives: the download stops at the page with e4 (known) and e3 (not a movement).
        tr.set(timeline: [event("e6", "2024-06-11T10:00:00.000+0000", "Renfe", -12)] + timeline)
        let pagesBefore = tr.pages
        guard case .ok(let new2, let updated2) = await engine.sync() else {
            Issue.record("second sync should succeed")
            return
        }
        #expect(new2 == 1)
        #expect(updated2 == 0)
        #expect(tr.pages - pagesBefore == 2)
        #expect(tr.knownIDsRequests.last == ["e1", "e2", "e4", "e5"])

        let log = try await repo.syncLog()
        #expect(log.map(\.outcome) == ["ok", "ok"])
        #expect(log.first?.newCount == 1)
    }

    @Test("without a valid session the result is loginRequired")
    func loginRequired() async throws {
        let repo = try makeRepository()
        let tr = FakeTradeRepublic(timeline: timeline, sessionValid: false)
        let engine = SyncEngine(client: tr, repository: repo)
        guard case .loginRequired = await engine.sync() else {
            Issue.record("expected loginRequired")
            return
        }
        #expect(try await repo.transactions().isEmpty)
        #expect(try await repo.syncLog().first?.outcome == "loginRequired")
    }

    @Test("an expired session during the download is loginRequired too")
    func unauthorizedDuringSync() async throws {
        let repo = try makeRepository()
        let tr = FakeTradeRepublic(timeline: timeline)
        tr.failTimeline(TRClientError.unauthorized)
        guard case .loginRequired = await SyncEngine(client: tr, repository: repo).sync() else {
            Issue.record("expected loginRequired")
            return
        }
    }

    @Test("other errors fail the sync and are logged")
    func failure() async throws {
        let repo = try makeRepository()
        let tr = FakeTradeRepublic(timeline: timeline)
        tr.failTimeline(TRClientError.timeout)
        guard case .failed(let error) = await SyncEngine(client: tr, repository: repo).sync() else {
            Issue.record("expected failed")
            return
        }
        #expect(error as? TRClientError == .timeout)
        let entry = try #require(try await repo.syncLog().first)
        #expect(entry.outcome == "failed")
        #expect(entry.message == TRClientError.timeout.errorDescription)
    }

    @Test("a portfolio failure does not fail the sync")
    func portfolioFailure() async throws {
        let repo = try makeRepository()
        let tr = FakeTradeRepublic(timeline: timeline)
        tr.failPortfolio(TRClientError.timeout)
        guard case .ok(let new, _) = await SyncEngine(client: tr, repository: repo).sync() else {
            Issue.record("expected ok")
            return
        }
        #expect(new == 4)
        #expect(try await repo.snapshots().isEmpty)
        #expect(try await repo.syncLog().first?.message?.hasPrefix("No se ha podido actualizar la cartera") == true)
    }
}
