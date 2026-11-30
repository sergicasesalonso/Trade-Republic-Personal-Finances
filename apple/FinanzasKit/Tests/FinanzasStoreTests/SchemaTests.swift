import FinanceCore
import Foundation
import SwiftData
import Testing

@testable import FinanzasStore

@Suite("SwiftData schema", .serialized)
struct SchemaTests {
    @Test("in-memory containers are independent")
    func independentContainers() throws {
        let first = ModelContext(try FinanzasSchema.makeInMemoryContainer())
        let second = ModelContext(try FinanzasSchema.makeInMemoryContainer())
        first.insert(
            TransactionRecord(
                id: "1", timestamp: .now, date: "2024-01-01", title: "A", subtitle: "", eventType: "X",
                amount: -1, currency: "EUR", category: "Compras", merchant: "A"))
        try first.save()
        #expect(try first.fetchCount(FetchDescriptor<TransactionRecord>()) == 1)
        #expect(try second.fetchCount(FetchDescriptor<TransactionRecord>()) == 0)
    }

    @Test("category kind round-trips through its raw value")
    func categoryKind() throws {
        let record = CategoryRecord(name: "Vivienda", kind: .expense, fixed: true)
        record.kind = .excluded
        #expect(record.kindRaw == "excluido")
        record.kindRaw = "desconocido"
        #expect(record.kind == .expense)
    }
}
