<#
.SYNOPSIS
    Desinstala Finanzas de este PC (Windows).

.DESCRIPTION
    Cierra Finanzas y quita los accesos directos del menú Inicio y el inicio con
    Windows. Con -RemoveEnv borra también el entorno de Python. Tus datos
    (movimientos, ajustes) NO se borran salvo que pases -RemoveData, que además
    olvida el teléfono y el PIN guardados y pide confirmación.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
    powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -RemoveEnv
    powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -RemoveEnv -RemoveData
#>
[CmdletBinding()]
param(
    [string]$EnvDir = (Join-Path $env:LOCALAPPDATA 'Finanzas\app-env'),
    [string]$DataDir = (Join-Path $env:LOCALAPPDATA 'Finanzas'),
    [switch]$RemoveEnv,
    [switch]$RemoveData,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$Py = Join-Path $EnvDir 'Scripts\python.exe'

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

if ($RemoveData -and -not $Force) {
    Write-Host "Se borrarán TODOS tus datos de Finanzas en $DataDir (movimientos, ajustes y sesión)," -ForegroundColor Yellow
    Write-Host 'además del teléfono y el PIN guardados. Esto no se puede deshacer.' -ForegroundColor Yellow
    $answer = Read-Host 'Escribe BORRAR para confirmar'
    if ($answer -ne 'BORRAR') {
        Write-Host 'Cancelado: no se ha borrado nada.'
        exit 1
    }
}

# 1. Cerrar Finanzas ----------------------------------------------------------------
if (Test-Path $Py) {
    Write-Step 'Cerrando Finanzas'
    # Se espera (hasta 15 s) a que termine: Windows no deja borrar los ficheros que tiene abiertos.
    $ErrorActionPreference = 'Continue'
    & $Py -c "import sys; from finanzas.agent import instance; sys.exit(0 if instance.stop(timeout=15) else 3)" 2>$null | Out-Null
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -eq 3) {
        Write-Warning 'Finanzas no se ha cerrado. Ciérralo desde el icono de la bandeja («Salir») si algo falla.'
    }
}

# 2. Accesos directos e inicio con Windows ---------------------------------------------
Write-Step 'Quitando los accesos directos'
$Programs = [Environment]::GetFolderPath('Programs')
$Startup = [Environment]::GetFolderPath('Startup')
foreach ($link in @(
        (Join-Path $Programs 'Finanzas.lnk'),
        (Join-Path $Programs 'Finanzas (panel).lnk'),
        (Join-Path $Startup 'Finanzas.lnk'))) {
    Remove-Item $link -ErrorAction SilentlyContinue
}
Remove-Item 'HKCU:\Software\Classes\AppUserModelId\Finanzas' -Recurse -ErrorAction SilentlyContinue

# 3. Datos (solo si se pide) ------------------------------------------------------------
if ($RemoveData) {
    if (Test-Path $Py) {
        Write-Step 'Olvidando el teléfono y el PIN'
        & $Py -c "from finanzas.tr import credentials; credentials.clear()" | Out-Null
    }
    Write-Step "Borrando los datos en $DataDir"
    Remove-Item $DataDir -Recurse -Force -ErrorAction SilentlyContinue
}
if ($RemoveEnv -and (Test-Path $EnvDir)) {
    Write-Step "Borrando el entorno en $EnvDir"
    Remove-Item $EnvDir -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
Write-Host 'Finanzas se ha desinstalado.' -ForegroundColor Green
if (-not $RemoveData) { Write-Host "Tus datos siguen en $DataDir" }
