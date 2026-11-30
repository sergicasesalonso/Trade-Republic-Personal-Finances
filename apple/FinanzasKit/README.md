# FinanzasKit

Núcleo en Swift de la app nativa de Finanzas (iPhone y Mac). Es un paquete SPM
en Swift 6 (concurrencia estricta) para iOS 18 y macOS 15, sin UIKit ni AppKit.

## Módulos

- **FinanceCore**: lógica pura con tipos `Sendable`. Lee `categories.json`
  (`CategorySpec`), clasifica movimientos (`Categorizer`, misma lógica que
  `finanzas/categories.py`, con las pistas del icono de Trade Republic),
  normaliza el nombre del comercio (`MerchantNormalizer`), importa eventos del
  timeline (`EventImporter`),
  calcula resúmenes y el presupuesto diario (`BudgetEngine`, `DailyPlan`) y
  formatea importes en es_ES (`Money`, `SpanishDate`).
- **TRClient**: cliente de Trade Republic, port del protocolo de pytr 0.4.10.
  Login web v2 (`LoginService`), sesión con cookies en el Llavero (`TRSession`,
  `KeychainStore`), websocket (`TRSocket`) y llamadas de timeline y cartera
  (`TradeRepublicClient`).
- **FinanzasStore**: persistencia con SwiftData (`FinanceRepository`, un
  `@ModelActor`) y la sincronización completa (`SyncEngine`).

## categories.json

La fuente única es `shared/categories.json`. SPM no puede leer ficheros fuera
del paquete, así que hay una copia en `Sources/FinanceCore/Resources/`. Tras
cambiar el original:

```sh
scripts/sync_shared.sh          # copia el fichero
scripts/sync_shared.sh --check  # lo que comprueba la CI
```

## Tests

Necesitan macOS con Xcode 16 o posterior:

```sh
swift test --package-path apple/FinanzasKit
```

Incluyen los vectores compartidos con Python (`shared/fixtures`). Ningún test
se conecta a Trade Republic: el HTTP usa un `URLProtocol` simulado y el
websocket un transporte falso. Los tests del Llavero real solo se ejecutan con
`FINANZAS_KEYCHAIN_TESTS=1`.
