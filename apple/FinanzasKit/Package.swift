// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "FinanzasKit",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "FinanceCore", targets: ["FinanceCore"]),
        .library(name: "TRClient", targets: ["TRClient"]),
        .library(name: "FinanzasStore", targets: ["FinanzasStore"]),
    ],
    targets: [
        .target(
            name: "FinanceCore",
            resources: [.copy("Resources/categories.json")]
        ),
        .target(
            name: "TRClient",
            dependencies: ["FinanceCore"]
        ),
        .target(
            name: "FinanzasStore",
            dependencies: ["FinanceCore", "TRClient"]
        ),
        .testTarget(
            name: "FinanceCoreTests",
            dependencies: ["FinanceCore"]
        ),
        .testTarget(
            name: "TRClientTests",
            dependencies: ["TRClient", "FinanceCore"]
        ),
        .testTarget(
            name: "FinanzasStoreTests",
            dependencies: ["FinanzasStore", "TRClient", "FinanceCore"]
        ),
    ],
    swiftLanguageModes: [.v6]
)
