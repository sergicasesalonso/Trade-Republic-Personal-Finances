<#
.SYNOPSIS
    Instala Finanzas en este PC (Windows).

.DESCRIPTION
    1. Instala uv si no está (instalador oficial de astral.sh).
    2. Crea un entorno de Python en %LOCALAPPDATA%\Finanzas\app-env e instala
       Finanzas desde esta carpeta (modo editable: la carpeta del repositorio
       tiene que quedarse donde está).
    3. Crea los accesos directos del menú Inicio «Finanzas» (bandeja del sistema,
       sin ventana de consola) y «Finanzas (panel)».
    4. Hace que Finanzas se inicie con Windows (el mismo acceso directo que el
       interruptor «Iniciar con Windows» de Ajustes).
    5. Abre Finanzas.

    Tus datos se guardan en %LOCALAPPDATA%\Finanzas y no se tocan.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
[CmdletBinding()]
param(
    [string]$EnvDir = (Join-Path $env:LOCALAPPDATA 'Finanzas\app-env'),
    [string]$Python = '3.12',
    [switch]$NoAutostart,
    [switch]$NoShortcuts,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$Repo = $PSScriptRoot
$Icon = Join-Path $Repo 'assets\icon\app.ico'

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$Description) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $Target
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $Repo
    $link.IconLocation = "$Icon,0"
    $link.Description = $Description
    $link.Save()
}

# Cierra el agente si está en marcha y espera (hasta 15 s) a que termine: Windows no
# deja sobrescribir los ficheros que tiene abiertos y el agente nuevo no arrancaría.
function Stop-Finanzas([string]$PythonExe) {
    if (-not (Test-Path $PythonExe)) { return }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $PythonExe -c "import sys; from finanzas.agent import instance; sys.exit(0 if instance.stop(timeout=15) else 3)" 2>$null | Out-Null
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($code -eq 3) {
        Write-Warning 'Finanzas no se ha cerrado. Ciérralo desde el icono de la bandeja («Salir») si algo falla.'
    }
}

# 1. uv ----------------------------------------------------------------------
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Step 'Instalando uv (gestor de entornos de Python)'
    powershell -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
    $env:Path = (Join-Path $env:USERPROFILE '.local\bin') + ';' + $env:Path
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw 'No se ha podido instalar uv. Instálalo a mano desde https://docs.astral.sh/uv/ y vuelve a ejecutar este script.'
    }
}

# 2. Entorno -------------------------------------------------------------------
$Py = Join-Path $EnvDir 'Scripts\python.exe'
$PyW = Join-Path $EnvDir 'Scripts\pythonw.exe'
if (Test-Path $Py) {
    # Si ya había un agente en marcha, se cierra antes de instalar la versión nueva.
    Stop-Finanzas $Py
} else {
    Write-Step "Creando el entorno en $EnvDir"
    uv venv --python $Python $EnvDir
    if ($LASTEXITCODE -ne 0) { throw 'No se ha podido crear el entorno de Python.' }
}
Write-Step 'Instalando Finanzas y sus dependencias'
uv pip install --python $Py -e "$Repo[desktop]"
if ($LASTEXITCODE -ne 0) { throw 'No se han podido instalar las dependencias.' }
if (-not (Test-Path $PyW)) { $PyW = $Py }

# Por si se ha abierto mientras tanto: al final tiene que arrancar la versión nueva.
Stop-Finanzas $Py

# 3. Menú Inicio -----------------------------------------------------------------
if (-not $NoShortcuts) {
    Write-Step 'Creando los accesos directos del menú Inicio'
    $Programs = [Environment]::GetFolderPath('Programs')
    New-Shortcut (Join-Path $Programs 'Finanzas.lnk') $PyW '-m finanzas agent' `
        'Finanzas: sincroniza Trade Republic en segundo plano'
    New-Shortcut (Join-Path $Programs 'Finanzas (panel).lnk') $PyW '-m finanzas dashboard' `
        'Abre el panel de Finanzas'
}

# 4. Inicio con Windows -------------------------------------------------------------
$Startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Finanzas.lnk'
if ($NoAutostart) {
    Remove-Item $Startup -ErrorAction SilentlyContinue
} else {
    Write-Step 'Activando «Iniciar con Windows»'
    New-Shortcut $Startup $PyW '-m finanzas agent --background' `
        'Finanzas: sincroniza Trade Republic en segundo plano'
    & $Py -c "from finanzas import prefs; prefs.put(prefs.AUTOSTART, True)" | Out-Null
}

# 5. Arrancar ------------------------------------------------------------------------
if (-not $NoLaunch) {
    Write-Step 'Abriendo Finanzas'
    Start-Process -FilePath $PyW -ArgumentList '-m', 'finanzas', 'agent' -WorkingDirectory $Repo
}

Write-Host ''
Write-Host 'Listo. Finanzas está en la bandeja del sistema (junto al reloj) y en el menú Inicio.' -ForegroundColor Green
Write-Host "Entorno: $EnvDir"
Write-Host 'Para desinstalar: powershell -ExecutionPolicy Bypass -File .\uninstall.ps1'
