<#
.SYNOPSIS
    Verifica la integridad criptográfica (sellos SHA-256) y ejecuta todas las suites de pruebas offline (sin llamadas a LLM ni red).

.PARAMETER PythonOverride
    Ejecutable de Python opcional para verificar sellos si aún no se ejecutó `.\setup.ps1` completo.
#>
param(
    [string]$PythonOverride = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

$p1v4Py = if ($PythonOverride) { $PythonOverride } else { Join-Path $RepoRoot "P1v4\agentesGPT\.venv-native\Scripts\python.exe" }
$p032Py = if ($PythonOverride) { $PythonOverride } else { Join-Path $RepoRoot "agentes_v2_luna\agentesGPT\.venv-native\Scripts\python.exe" }
$b0Py   = if ($PythonOverride) { $PythonOverride } else { Join-Path $RepoRoot "b0_campana\.venv\Scripts\python.exe" }

if (-not (Test-Path $p1v4Py)) {
    throw "No se encontró $p1v4Py. Ejecute primero .\setup.ps1"
}

Write-Host "=== [0/3] Auditando ausencia de credenciales, tokens y archivos sensibles ===" -ForegroundColor Cyan
& $p1v4Py -B -c "
import pathlib, re, subprocess, sys

repo = pathlib.Path(r'$RepoRoot')
if (repo / '.git').exists():
    candidates = subprocess.check_output(['git', '-C', str(repo), 'ls-files', '--cached', '--others', '--exclude-standard'], text=True).splitlines()
else:
    candidates = [p.relative_to(repo).as_posix() for p in repo.rglob('*') if p.is_file()]

secret_rx = re.compile(r'(AIza[0-9A-Za-z_-]{16,}|sk-[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,}|eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}|GOOGLE_API_KEY\s*=\s*\S+|OPENAI_API_KEY\s*=\s*\S+)')
bad_files = []
bad_secrets = []

for rel in sorted(set(candidates)):
    p = repo / rel
    if not p.is_file():
        continue
    low = p.name.lower()
    if low == '.env' or low.startswith('.env.') and low != '.env.example' or low in ('auth.json', 'kubeconfig', '.npmrc') or p.suffix.lower() in ('.pem', '.key', '.pfx', '.p12'):
        bad_files.append(rel)
    if p.stat().st_size < 10 * 1024 * 1024 and p.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.gif', '.ico', '.zip', '.woff', '.woff2', '.ttf', '.pb'):
        txt = p.read_text(encoding='utf-8', errors='replace')
        m = secret_rx.search(txt)
        if m:
            bad_secrets.append(f'{rel}: {m.group(0)[:16]}...')

if bad_files or bad_secrets:
    print('  [FALLO] Se detectaron archivos o cadenas sensibles:', bad_files, bad_secrets)
    sys.exit(1)
print(f'  [OK] {len(set(candidates))} archivos rastreables auditados: 0 credenciales, 0 claves API y 0 tokens.')
"
if ($LASTEXITCODE -ne 0) { throw "Falló la auditoría de seguridad." }

Write-Host "`n=== [1/3] Verificando sellos criptográficos SHA-256 (congelamientos) ===" -ForegroundColor Cyan
& $p1v4Py -B -c "
import hashlib, json, pathlib, sys

repo = pathlib.Path(r'$RepoRoot')
ok_all = True

def sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

# 1. Cadena sellada de p1-0.3.2 (base + campana + propios29)
chains = [
    ('p1-0.3.2 (agentes_v2_luna)', repo / 'agentes_v2_luna/agentesGPT', [
        'CONGELAMIENTO_p1-0.3.2.json',
        'CONGELAMIENTO_p1-0.3.2-campana.json',
        'CONGELAMIENTO_p1-0.3.2-propios29.json',
    ]),
    ('p1-0.4.0 / P1v4', repo / 'P1v4/agentesGPT', [
        'CONGELAMIENTO_p1-0.4.0.json',
        'CONGELAMIENTO_p1-0.4.0-campana.json',
        'CONGELAMIENTO_p1-0.4.0-propios29.json',
        'CONGELAMIENTO_p1-0.4.0-propios29-adenda.json',
    ]),
]

for label, root, seals in chains:
    merged = {}
    for s in seals:
        d = json.loads((root / s).read_text(encoding='utf-8'))
        merged.update(d['files'])
    bad = [k for k, h in merged.items() if not (root / k).is_file() or sha(root / k) != h]
    if bad:
        print(f'  [FALLO] {label}: {len(bad)} diferencias -> {bad[:5]}')
        ok_all = False
    else:
        print(f'  [OK] {label}: {len(merged)} archivos coinciden byte a byte con la cadena de sellos')

# 2. Sellos FREEZE de B0 (FREEZE.json base + FREEZE_B0_v3.json de v1.1.0 con el diff documentado a v1.2.0)
b0_root = repo / 'b0_campana'
for fname, allowed_v120_diff in (('FREEZE.json', set()), ('FREEZE_B0_v3.json', {'mm/b0_mm/__init__.py', 'mm/b0_mm/diagnose_mm.py'})):
    d = json.loads((b0_root / fname).read_text(encoding='utf-8'))
    files = d.get('files', {})
    bad = []
    expected_diff = []
    for k, entry in files.items():
        expected = entry['sha256'] if isinstance(entry, dict) else entry
        if not (b0_root / k).is_file() or sha(b0_root / k) != expected:
            if k in allowed_v120_diff and (b0_root / k).is_file():
                expected_diff.append(k)
            else:
                bad.append(k)
    if bad:
        print(f'  [FALLO] B0 {fname}: {len(bad)} diferencias inesperadas -> {bad[:5]}')
        ok_all = False
    elif expected_diff:
        print(f'  [OK] B0 {fname}: {len(files) - len(expected_diff)}/{len(files)} archivos intactos de v1.1.0 + diff documentado v1.2.0 ({expected_diff})')
    else:
        print(f'  [OK] B0 {fname}: {len(files)} archivos coinciden byte a byte')

sys.exit(0 if ok_all else 1)
"
if ($LASTEXITCODE -ne 0) { throw "Falló la verificación de sellos SHA-256." }

Write-Host "`n=== [2/3] Ejecutando suites de pruebas automatizadas (offline, sin gasto de modelo) ===" -ForegroundColor Cyan

Write-Host "-> exportador (pytest)..."
& $p1v4Py -B -m pytest (Join-Path $RepoRoot "exportador\tests") -q
if ($LASTEXITCODE -ne 0) { throw "Fallaron tests de exportador" }

Write-Host "-> ejecutor_campana (pytest)..."
Push-Location (Join-Path $RepoRoot "ejecutor_campana")
try {
    & $p1v4Py -B -m pytest tests -q
    if ($LASTEXITCODE -ne 0) { throw "Fallaron tests de ejecutor_campana" }
} finally {
    Pop-Location
}

if (Test-Path $b0Py) {
    Write-Host "-> b0_campana (pytest reglas K8s y motor multimodal b0_mm 1.2.0)..."
    $b0Root = Join-Path $RepoRoot "b0_campana"
    $prevPyPath = $env:PYTHONPATH
    $env:PYTHONPATH = (@(
        "$b0Root\core\src", "$b0Root\rca_k8s", "$b0Root\convert", "$b0Root\convert_rcaeval",
        "$b0Root\rcaeval_to_case", "$b0Root\combine", "$b0Root\drive", "$b0Root\diagnose",
        "$b0Root\dtf", "$b0Root\mm", "$b0Root\pipeline"
    ) -join ";")
    Push-Location $b0Root
    try {
        & $b0Py -B -m pytest tests -q
        if ($LASTEXITCODE -ne 0) { throw "Fallaron tests K8s de b0_campana" }
        Push-Location (Join-Path $b0Root "mm")
        try {
            & $b0Py -B -m pytest tests -q
            if ($LASTEXITCODE -ne 0) { throw "Fallaron tests b0_mm de b0_campana" }
        } finally {
            Pop-Location
        }
    } finally {
        $env:PYTHONPATH = $prevPyPath
        Pop-Location
    }
}

if (Test-Path $p032Py) {
    Write-Host "-> agentes_v2_luna / p1-0.3.2 (pytest)..."
    & $p032Py -B -m pytest -c (Join-Path $RepoRoot "agentes_v2_luna\agentesGPT\pyproject.toml") (Join-Path $RepoRoot "agentes_v2_luna\agentesGPT\tests") -q
    if ($LASTEXITCODE -ne 0) { throw "Fallaron tests de agentes_v2_luna" }
}

if (-not $PythonOverride) {
    Write-Host "-> P1v4 / p1-0.4.0 (pytest, incluye test_separacion_p032)..."
    Remove-Item Env:RCA_CODEX_EXE -ErrorAction SilentlyContinue
    & $p1v4Py -B -m pytest -c (Join-Path $RepoRoot "P1v4\agentesGPT\pyproject.toml") (Join-Path $RepoRoot "P1v4\agentesGPT\tests") -q
    if ($LASTEXITCODE -ne 0) { throw "Fallaron tests de P1v4" }
}

Write-Host "`nTodas las verificaciones de integridad y suites de pruebas pasaron correctamente." -ForegroundColor Green
