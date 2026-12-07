<#
.SYNOPSIS
    Configuración reproducible post-clonado del repositorio de Tesis (B0, B1, P1 p1-0.3.2, P1v4 p1-0.4.0, exportador y ejecutor).

.DESCRIPTION
    1. Despliega la copia única de `datasets/` dentro de `agentes_v2_luna/` y `P1v4/` como directorios reales (requerido por el control de seguridad de `OnlineCaseSource`, que prohíbe enlaces simbólicos/junctions fuera de la carpeta del agente).
    2. Crea e instala los entornos virtuales de Python (`.venv-native` en `agentes_v2_luna/agentesGPT` y `P1v4/agentesGPT`, y `.venv` en `b0_campana`).
    3. Instala localmente `@openai/codex@0.167.2` (o copia un `codex.exe` existente si se pasa `-CodexSourceDir`) en las rutas esperadas por los agentes.

.PARAMETER DatasetsOnly
    Solo despliega las carpetas de `datasets/` en `agentes_v2_luna/` y `P1v4/` (sin instalar entornos virtuales ni Codex).

.PARAMETER SkipVenv
    Omite la creación de entornos virtuales de Python.

.PARAMETER SkipCodex
    Omite la instalación de Codex CLI 0.167.2.

.PARAMETER PythonExe
    Ejecutable base de Python 3.11-3.13 a utilizar (por defecto busca `py -3.12`, `py -3.13` o `python`).

.PARAMETER CodexSourceDir
    Carpeta opcional con un árbol local ya descargado de `x86_64-pc-windows-msvc` de Codex 0.167.2 para evitar descargar por npm.
#>
param(
    [Alias("LinkOnly")]
    [switch]$DatasetsOnly,
    [switch]$SkipVenv,
    [switch]$SkipCodex,
    [string]$PythonExe = "",
    [string]$CodexSourceDir = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== [1/3] Desplegando datasets en carpetas autorizadas de los agentes ===" -ForegroundColor Cyan
$fixtureNames = @("fixtures_rcaeval", "fixtures_propios_v4", "fixtures_reales")
$targets = @("agentes_v2_luna", "P1v4")

foreach ($t in $targets) {
    foreach ($fn in $fixtureNames) {
        $srcDir = Join-Path $RepoRoot "datasets\$fn"
        $destPath = Join-Path $RepoRoot "$t\$fn"
        if (-not (Test-Path $srcDir)) {
            throw "No se encontró el dataset base: $srcDir"
        }
        if (Test-Path $destPath) {
            $item = Get-Item -Force $destPath
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                cmd /c rmdir "$destPath" | Out-Null
            }
        }
        if (Test-Path $destPath) {
            Write-Host "  [OK] Ya existe directorio real: $t\$fn"
        } else {
            Copy-Item -Recurse -Force $srcDir $destPath
            Write-Host "  [COPIADO] datasets\$fn -> $t\$fn"
        }
    }
}

if ($DatasetsOnly) {
    Write-Host "`nDatasets desplegados correctamente (-DatasetsOnly)." -ForegroundColor Green
    exit 0
}

function Resolve-BasePython([string]$requested) {
    if ($requested) { return @($requested) }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($ver in @("-3.12", "-3.13", "-3.11")) {
            & py $ver --version *> $null
            if ($LASTEXITCODE -eq 0) { return @("py", $ver) }
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        return @("python")
    }
    throw "No se encontró Python 3.11-3.13 en PATH. Instale Python 3.12 (recomendado) o indique -PythonExe."
}

if (-not $SkipVenv) {
    Write-Host "`n=== [2/3] Configurando entornos virtuales de Python ===" -ForegroundColor Cyan
    $pyCmd = Resolve-BasePython $PythonExe
    $pyExe = $pyCmd[0]
    $pyArgs = if ($pyCmd.Count -gt 1) { $pyCmd[1..($pyCmd.Count - 1)] } else { @() }

    $lockAgentes = Join-Path $RepoRoot "P1v4\agentesGPT\requirements.venv-native.lock.txt"
    foreach ($venvRel in @("P1v4\agentesGPT\.venv-native", "agentes_v2_luna\agentesGPT\.venv-native")) {
        $venvPath = Join-Path $RepoRoot $venvRel
        $venvPy = Join-Path $venvPath "Scripts\python.exe"
        if (-not (Test-Path $venvPy)) {
            Write-Host "  Creando $venvRel ..."
            & $pyExe @pyArgs -m venv $venvPath
            if ($LASTEXITCODE -ne 0) { throw "Falló la creación de $venvRel" }
        }
        Write-Host "  Instalando dependencias fijadas en $venvRel ..."
        & $venvPy -B -m pip install --upgrade pip *> $null
        & $venvPy -B -m pip install -r $lockAgentes
        if ($LASTEXITCODE -ne 0) { throw "Falló pip install en $venvRel" }
    }

    # Entorno virtual de B0 + registro de subpaquetes locales (.pth)
    $b0Root = Join-Path $RepoRoot "b0_campana"
    $b0Venv = Join-Path $b0Root ".venv"
    $b0Py = Join-Path $b0Venv "Scripts\python.exe"
    if (-not (Test-Path $b0Py)) {
        Write-Host "  Creando b0_campana\.venv ..."
        & $pyExe @pyArgs -m venv $b0Venv
        if ($LASTEXITCODE -ne 0) { throw "Falló la creación de b0_campana\.venv" }
    }
    Write-Host "  Instalando dependencias fijadas en b0_campana\.venv ..."
    & $b0Py -B -m pip install --upgrade pip *> $null
    & $b0Py -B -m pip install -r (Join-Path $b0Root "requirements.lock.txt")
    if ($LASTEXITCODE -ne 0) { throw "Falló pip install en b0_campana\.venv" }

    $pthPaths = @(
        (Join-Path $b0Root "core\src"),
        (Join-Path $b0Root "rca_k8s"),
        (Join-Path $b0Root "convert"),
        (Join-Path $b0Root "convert_rcaeval"),
        (Join-Path $b0Root "rcaeval_to_case"),
        (Join-Path $b0Root "combine"),
        (Join-Path $b0Root "drive"),
        (Join-Path $b0Root "diagnose"),
        (Join-Path $b0Root "dtf"),
        (Join-Path $b0Root "mm"),
        (Join-Path $b0Root "pipeline")
    )
    $pthFile = Join-Path $b0Venv "Lib\site-packages\b0_subpackages.pth"
    Set-Content -Path $pthFile -Value ($pthPaths -join "`n") -Encoding UTF8
    Write-Host "  [OK] Subpaquetes de B0 registrados en b0_subpackages.pth"
}

if (-not $SkipCodex) {
    Write-Host "`n=== [3/3] Configurando Codex CLI 0.167.2 ===" -ForegroundColor Cyan
    $p1v4CodexVendor = Join-Path $RepoRoot "P1v4\tools\codex-0.167.2\x86_64-pc-windows-msvc"
    $p1v4CodexExe = Join-Path $p1v4CodexVendor "bin\codex.exe"
    $rootCodexDir = Join-Path $RepoRoot "codex-0.167.2"
    $rootCodexVendor = Join-Path $rootCodexDir "node_modules\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc"

    if ($CodexSourceDir -and (Test-Path (Join-Path $CodexSourceDir "bin\codex.exe"))) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $p1v4CodexVendor) | Out-Null
        Copy-Item -Recurse -Force $CodexSourceDir $p1v4CodexVendor
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $rootCodexVendor) | Out-Null
        Copy-Item -Recurse -Force $CodexSourceDir $rootCodexVendor
        Write-Host "  [OK] Codex 0.167.2 copiado desde $CodexSourceDir"
    } elseif (-not (Test-Path $p1v4CodexExe)) {
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            Write-Warning "No se encontró 'npm' en PATH para descargar @openai/codex@0.167.2 automáticamente."
            Write-Warning "Instale Node.js/npm y vuelva a correr .\setup.ps1, o indique -CodexSourceDir."
        } else {
            New-Item -ItemType Directory -Force -Path $rootCodexDir | Out-Null
            Write-Host "  Descargando @openai/codex@0.167.2 con npm ..."
            Push-Location $rootCodexDir
            try {
                & npm install --no-save "@openai/codex@0.167.2"
                if ($LASTEXITCODE -ne 0) { throw "Falló npm install @openai/codex@0.167.2" }
            } finally {
                Pop-Location
            }
            $candidates = Get-ChildItem -Path $rootCodexDir -Recurse -Filter "codex.exe" -File
            if ($candidates.Count -eq 0) {
                throw "No se encontró codex.exe tras instalar @openai/codex@0.167.2"
            }
            $vendorDir = $candidates[0].Directory.Parent.FullName
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $p1v4CodexVendor) | Out-Null
            Copy-Item -Recurse -Force $vendorDir $p1v4CodexVendor
            Write-Host "  [OK] Codex 0.167.2 instalado en codex-0.167.2\ y P1v4\tools\codex-0.167.2\"
        }
    } else {
        Write-Host "  [OK] Codex 0.167.2 ya está instalado en P1v4\tools\codex-0.167.2\"
    }
}

Write-Host "`nConfiguración completada. Ejecute .\verify.ps1 para verificar sellos SHA-256 y suites de pruebas." -ForegroundColor Green
