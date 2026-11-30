import FinanceCore
import Foundation
import TRClient

/// Outcome of a synchronization.
public enum SyncResult: Sendable {
    case ok(new: Int, updated: Int)
    /// The saved session is gone; the app has to show the login.
    case loginRequired
    case failed(any Error)

    /// Value stored in the sync log.
    public var outcome: String {
        switch self {
        case .ok: "ok"
        case .loginRequired: "loginRequired"
        case .failed: "failed"
        }
    }
}

/// Orchestrates a sync: resume the session → download the new timeline pages →
/// import → categorize and upsert → portfolio snapshot → log.
///
/// A failed portfolio download does not fail the sync (like the desktop app);
/// it is noted in the log. Concurrent calls share the running sync.
public actor SyncEngine {
    private let client: any TradeRepublicService
    private let repository: FinanceRepository
    private let importer: EventImporter
    private let now: @Sendable () -> Date
    private var running: Task<SyncResult, Never>?

    public init(
        client: any TradeRepublicService,
        repository: FinanceRepository,
        importer: EventImporter = EventImporter(),
        now: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.client = client
        self.repository = repository
        self.importer = importer
        self.now = now
    }

    public func sync(includePortfolio: Bool = true) async -> SyncResult {
        if let running { return await running.value }
        let task = Task { await self.perform(includePortfolio: includePortfolio) }
        running = task
        defer { running = nil }
        return await task.value
    }

    private func perform(includePortfolio: Bool) async -> SyncResult {
        let startedAt = now()
        var note: String?
        let result: SyncResult
        do {
            result = try await run(includePortfolio: includePortfolio, note: &note)
        } catch {
            result = SyncEngine.requiresLogin(error) ? .loginRequired : .failed(error)
            note = error.localizedDescription
        }
        var counts = (new: 0, updated: 0)
        if case .ok(let new, let updated) = result { counts = (new, updated) }
        try? await repository.logSync(
            startedAt: startedAt, finishedAt: now(), outcome: result.outcome, newCount: counts.new,
            updatedCount: counts.updated, message: note)
        return result
    }

    private func run(includePortfolio: Bool, note: inout String?) async throws -> SyncResult {
        guard try await client.resumeSession() else { return .loginRequired }
        let known = try await repository.knownTransactionIDs()
        let events = try await client.newTimelineEvents(knownIDs: known)
        let rows = importer.transactions(from: events)
        let counts = try await repository.upsert(transactions: rows)
        if includePortfolio {
            do {
                let snapshot = try await client.portfolioSnapshot()
                try await repository.savePortfolio(snapshot, timeZone: importer.timeZone)
            } catch let error where SyncEngine.requiresLogin(error) {
                throw error
            } catch {
                note = "No se ha podido actualizar la cartera: \(error.localizedDescription)"
            }
        }
        return .ok(new: counts.new, updated: counts.updated)
    }

    static func requiresLogin(_ error: any Error) -> Bool {
        (error as? TRClientError)?.requiresLogin == true
    }
}
