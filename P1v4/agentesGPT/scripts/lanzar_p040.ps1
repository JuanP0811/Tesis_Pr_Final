# Campaña p1-0.4.0 en el holdout RCAEval, 24 casos x 2 repeticiones (docs/PREREGISTRO_P040.md). CONSUME CUOTA.
# r2 empieza solo si r1 termina sin trabajos pendientes, interrumpidos ni con fallo de infraestructura.
# Reanudable: volver a ejecutarlo retoma donde quedó (campaign.py no repite trabajos terminados).
# uso: powershell -ExecutionPolicy Bypass -File scripts\lanzar_p040.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:RCA_CODEX_EXE = (Resolve-Path "..\tools\codex-0.167.2\x86_64-pc-windows-msvc\bin\codex.exe").Path
$py = ".\.venv-native\Scripts\python.exe"
$log = Join-Path $root "campaign_p040_lanzador.log"

function Write-Log($text) {
    $line = "{0} {1}" -f (Get-Date -Format s), $text
    Add-Content -Path $log -Value $line -Encoding utf8
    Write-Output $line
}

foreach ($rep in "r1", "r2") {
    $dir = "campaign_p040_holdout_$rep"
    & $py -B scripts\freeze.py verify CONGELAMIENTO_p1-0.4.0.json
    if ($LASTEXITCODE -ne 0) { Write-Log "ALTO: el congelamiento no verifica"; exit 2 }
    & $py -B scripts\freeze.py verify CONGELAMIENTO_p1-0.4.0-campana.json
    if ($LASTEXITCODE -ne 0) { Write-Log "ALTO: el sello de campaña no verifica"; exit 2 }
    Write-Log "inicio $dir"
    & $py -B scripts\campaign.py --campaign-dir $dir run --allow-model-request
    Write-Log "fin de la tanda de $dir (código $LASTEXITCODE); reintento de fallos de infraestructura"
    & $py -B scripts\campaign.py --campaign-dir $dir run --allow-model-request --retry-infra
    $counts = (& $py -B scripts\campaign.py --campaign-dir $dir status | Select-Object -Last 1)
    Write-Log "estado $dir : $counts"
    if ($counts -match "pending|infra_failure|interrupted") {
        Write-Log "ALTO: $dir no terminó limpio; no se empieza la repetición siguiente"
        exit 3
    }
}
Write-Log "campaña terminada"
