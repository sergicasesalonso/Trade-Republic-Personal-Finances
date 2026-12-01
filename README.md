# Finanzas personales con Trade Republic

Uso Trade Republic como cuenta principal y quería controlar mis gastos, pero
ninguna app de finanzas personales se conecta a Trade Republic de forma
automática. Así que me hice la mía. Esto es solo un proyecto personal que no pretendo deployear,
a no ser que exista interés para ello.

He intentado que tenga la misma UI que la original de Trade Republic. 

![Trade Republic UI](https://github.com/sergicasesalonso/Trade-Republic-Personal-Finances/blob/main/design/screenshot.png)


Es un programa que corre en mi ordenador: descarga los movimientos de mi cuenta
con [pytr](https://github.com/pytr-org/pytr) y me enseña un dashboard con mis
gastos por categoría, objetivos de ahorro mensuales, cuánto puedo gastar cada
día para cumplirlos y cómo va mi cartera.

Mis credenciales y mis datos no salen de mi ordenador: el teléfono y el PIN se
guardan en el almacén seguro del sistema y todo lo demás vive en la carpeta de
datos del usuario (`%LOCALAPPDATA%\Finanzas` en Windows; se puede cambiar con
`FINANZAS_DATA_DIR`).

## Instalación en Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

El instalador pone [uv](https://docs.astral.sh/uv/) si no está, crea un entorno
de Python en `%LOCALAPPDATA%\Finanzas\app-env` con Finanzas instalado desde
esta carpeta (que tiene que quedarse donde está), añade «Finanzas» y «Finanzas
(panel)» al menú Inicio, activa «Iniciar con Windows» y abre la app.

La primera vez se abre la bienvenida: escribo el teléfono y el PIN, confirmo el
acceso en la app de Trade Republic del móvil y se descarga todo el historial.
Desde ahí no tengo que hacer nada:

- Finanzas vive en la bandeja del sistema (junto al reloj) y sincroniza al
  encender el PC, al volver de la suspensión y cada 3 horas (se cambia en Ajustes).
- Si Trade Republic pide volver a confirmar el acceso, me llega un aviso de
  Windows; al pulsarlo se envía la petición al móvil.
- Opcionalmente, un aviso cada mañana con lo que puedo gastar hoy, y otro al
  llegar al 80 % y al 100 % del presupuesto del mes.
- El panel se abre en su propia ventana desde el icono o el menú Inicio, y se
  actualiza solo cuando llegan datos nuevos.

Para desinstalar: `.\uninstall.ps1` (añade `-RemoveEnv` para borrar el entorno
y `-RemoveData` para borrar también los datos, tras confirmarlo).

## Línea de comandos

```bash
pip install -e ".[desktop]"

finanzas agent           # icono en la bandeja (--background: sin abrir la ventana)
finanzas dashboard       # solo el panel, en una ventana
finanzas login           # iniciar sesión desde la terminal
finanzas sync            # sincronizar ahora (--full: todo el historial)
finanzas status          # cuándo fue la última sincronización
finanzas demo            # datos de ejemplo (también desde la bienvenida)
```

Sincronizar es seguro las veces que haga falta: solo descarga lo nuevo, no
duplica movimientos y respeta las categorías que he cambiado a mano. Los
registros están en `%LOCALAPPDATA%\Finanzas\logs`.

## Tests

```bash
pip install -e ".[dev,desktop]"
python -m pytest
```
