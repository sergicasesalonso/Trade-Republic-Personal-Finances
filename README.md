# Finanzas

**Finanzas personales para Trade Republic, en tu ordenador y al día sin hacer nada.**

Uso Trade Republic como cuenta principal y quería controlar mis gastos, pero
ninguna app de finanzas personales se conecta a Trade Republic. Así que me hice
la mía: se conecta sola a mi cuenta, clasifica cada movimiento y me dice cuánto
puedo gastar hoy para cumplir mis objetivos del mes. La interfaz sigue el estilo
de la app de Trade Republic.

![Finanzas: pantalla de inicio](design/screenshot.png)

## Qué hace

- **Sincronización automática.** Vive en la bandeja del sistema y descarga los
  movimientos nuevos y la cartera al encender el PC, al volver de la suspensión
  y cada 3 horas. Si Trade Republic pide volver a confirmar el acceso, aparece
  un aviso de Windows; al pulsarlo se envía la confirmación al móvil.
- **Gastos por categoría.** Cada movimiento se clasifica solo (supermercado,
  restaurantes, transporte, Bizum, suscripciones…) con reglas por comercio, el
  tipo de evento de Trade Republic y la categoría que el propio Trade Republic
  asigna al comercio. Si corriges una categoría, se respeta para siempre y puedes
  aplicarla a todos los movimientos de ese comercio con un clic.
- **Objetivos y gasto diario.** Fija un límite mensual o un objetivo de ahorro.
  Los gastos fijos (alquiler, facturas) se reservan al principio del mes y el
  resto se reparte en un presupuesto diario: «Puedes gastar hoy 24,32 €».
- **Avisos.** Opcionalmente, un aviso cada mañana con lo que puedes gastar hoy y
  otro al llegar al 80 % y al 100 % del presupuesto.
- **Cartera y patrimonio.** Posiciones con precio actual, efectivo y la
  evolución del patrimonio (una foto al día).
- **Datos de ejemplo** para probarla sin cuenta.

## Privacidad

Todo se queda en tu ordenador. No hay servidores intermedios: la app habla
directamente con Trade Republic, como su web.

- El teléfono y el PIN se guardan en el Administrador de credenciales de Windows.
- Los movimientos viven en una base SQLite en `%LOCALAPPDATA%\Finanzas`
  (se puede cambiar con la variable `FINANZAS_DATA_DIR`).
- El panel solo escucha en `127.0.0.1`.
- El repositorio comprueba en cada cambio que no se sube ningún dato personal.

## Instalación (Windows)

Necesitas Windows 10 u 11 y git. Clona el repositorio en una carpeta que no vayas
a mover y ejecuta:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

El instalador instala [uv](https://docs.astral.sh/uv/) si no está, crea un
entorno de Python en `%LOCALAPPDATA%\Finanzas\app-env`, añade «Finanzas» y
«Finanzas (panel)» al menú Inicio, activa «Iniciar con Windows» y abre la app.

La primera vez aparece la bienvenida: escribe tu teléfono y tu PIN, confirma el
acceso en la app de Trade Republic del móvil y se descarga todo el historial.
A partir de ahí no hay que hacer nada más.

Opciones del instalador: `-NoAutostart`, `-NoShortcuts`, `-NoLaunch`,
`-EnvDir <carpeta>`, `-Python <versión>`.

Para desinstalar: `.\uninstall.ps1`. Añade `-RemoveEnv` para borrar el entorno y
`-RemoveData` para borrar también los datos y las credenciales (pide confirmación).

## Uso

- **Icono de la bandeja**: abrir el panel, sincronizar ahora, confirmar el acceso,
  iniciar con Windows y salir.
- **Panel** (se abre en su propia ventana):
  - *Inicio*: lo que puedes gastar hoy, resumen del mes y últimos movimientos.
  - *Gastos*: gasto por categoría y comercio, y evolución de cada categoría.
  - *Objetivos*: límite o ahorro mensual, límites por categoría y ritmo de gasto.
  - *Movimientos*: búsqueda, filtros y recategorización.
  - *Cartera*: posiciones, reparto y patrimonio.
  - *Ajustes*: cuenta de Trade Republic, sincronización automática, avisos,
    categorías, reglas e historial de sincronizaciones.

### Línea de comandos

```bash
finanzas agent           # icono en la bandeja (--background: sin abrir la ventana)
finanzas dashboard       # solo el panel, en una ventana
finanzas login           # iniciar sesión desde la terminal
finanzas sync            # sincronizar ahora (--full: todo el historial)
finanzas status          # sesión y última sincronización
finanzas logout          # cerrar sesión y olvidar teléfono y PIN
finanzas demo            # generar datos de ejemplo
finanzas import FICHERO  # importar un all_events.json de pytr sin conectarse
```

Sincronizar es seguro las veces que haga falta: descarga lo nuevo y vuelve a
revisar las dos últimas semanas (pagos con tarjeta que se liquidan por otro
importe o se anulan), no duplica movimientos y respeta las categorías cambiadas
a mano. Los registros
están en `%LOCALAPPDATA%\Finanzas\logs`.

## Cómo está hecho

```
finanzas/          app de escritorio (Python)
  tr/              cliente de Trade Republic: login v2, sesión, timeline y cartera
  service.py       sincronización (incremental, con bloqueo entre procesos)
  agent/           icono de la bandeja, programador, avisos, ventana nativa
  ui/              componentes del panel (Streamlit)
app.py, app_pages/ páginas del panel
shared/            contrato común con la app nativa
  categories.json  categorías, reglas por comercio, tipos de evento
  design-tokens.json
  fixtures/        casos de prueba que ejecutan las dos implementaciones
apple/FinanzasKit  núcleo de la futura app para iPhone y Mac (Swift)
```

- La conexión con Trade Republic usa [pytr](https://github.com/pytr-org/pytr)
  como librería (login web v2 con confirmación en la app).
- La base de datos tiene migraciones versionadas: actualizar nunca pierde datos.
- Las reglas de clasificación están en `shared/categories.json`; al cambiarlas,
  los movimientos no editados a mano se reclasifican solos.
- `apple/FinanzasKit` es un paquete Swift con el mismo motor (clasificación,
  presupuesto, cliente de Trade Republic y almacenamiento SwiftData), probado en
  CI con los mismos casos de `shared/fixtures`. La app para iPhone y Mac todavía
  no está construida.

## Desarrollo

```bash
pip install -e ".[dev,desktop]"
python -m pytest           # tests
ruff check .               # estilo
finanzas demo && finanzas dashboard
```

CI ejecuta los tests en Windows y Linux (Python 3.11 y 3.12), los de
`FinanzasKit` en macOS y la comprobación de datos personales.

## Aviso

Proyecto personal, sin relación con Trade Republic. Usa la API no oficial de su
web, que puede cambiar en cualquier momento. Solo lee datos: no hace órdenes ni
transferencias.

## Licencia

[MIT](LICENSE)
