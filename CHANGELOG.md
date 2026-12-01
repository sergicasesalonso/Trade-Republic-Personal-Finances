# Cambios

## 1.0.0

Primera versión completa de la app de escritorio.

### Novedades

- **Sincronización automática.** Agente en la bandeja del sistema que sincroniza
  al arrancar, al volver de la suspensión y cada N horas (3 por defecto), con
  reintentos progresivos y avisos de Windows cuando hay que confirmar el acceso.
- **Login sin terminal.** Bienvenida con teléfono y PIN, confirmación en la app de
  Trade Republic o código del autenticador, y primera descarga completa.
- **Panel en ventana propia** que se actualiza solo cuando llegan datos nuevos,
  con barra de estado («Actualizado hace X min», «Sincronizar ahora»).
- **Instalador para Windows** (`install.ps1` / `uninstall.ps1`) con accesos en el
  menú Inicio e «Iniciar con Windows».
- **Avisos opcionales**: lo que puedes gastar hoy cada mañana y alertas al 80 % y
  100 % del presupuesto.
- **Ajustes ampliados**: cuenta de Trade Republic, intervalo de sincronización,
  avisos, historial de sincronizaciones y borrado real de categorías.
- **«Aplicar siempre a este comercio»** tras recategorizar un movimiento.
- **Comando `finanzas`** con `agent`, `dashboard`, `login`, `logout`, `sync`,
  `status`, `demo` e `import`.

### Mejoras

- Cliente de Trade Republic integrado (pytr como librería, login web v2): sin
  procesos externos ni lectura de la salida de la consola.
- Sincronización incremental: descarga lo nuevo y revisa las dos últimas semanas
  para corregir pagos que se liquidan por otro importe y quitar los anulados.
- La cartera se lee directamente de la API (posiciones, precios y efectivo).
- Clasificación mucho más precisa: Bizum (recibidos como reembolsos, enviados en
  su propia categoría), más comercios y la categoría de comercio de Trade
  Republic como último recurso. En una cuenta real, el gasto con tarjeta sin
  categoría bajó del 73 % al 3 %.
- Los ingresos previstos solo cuentan ingresos habituales (nómina, intereses).
- Como mucho una foto del patrimonio al día.
- Credenciales en el Administrador de credenciales de Windows en lugar de un
  fichero de texto.
- Datos en `%LOCALAPPDATA%\Finanzas`, con migraciones de la base de datos y copia
  automática de los datos de versiones anteriores.

### Base para la app nativa

- `shared/`: categorías, reglas, tokens de diseño y casos de prueba comunes.
- `apple/FinanzasKit`: motor en Swift (clasificación, presupuesto, cliente de
  Trade Republic y SwiftData) probado en CI con los mismos casos.
