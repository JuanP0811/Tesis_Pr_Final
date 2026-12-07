#!/usr/bin/env bash
# Campaña p1-0.3.2 (docs/PREREGISTRO_P032_RCAEVAL.md). Orden: holdout r1, egt12 r1, holdout r2, egt12 r2,
# holdout r3, egt12 r3. Una carpeta empieza solo si la anterior terminó sin trabajos pendientes.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"          # P1v4/agentesGPT, resuelto desde este script
PY="$ROOT/.venv-native/Scripts/python.exe"                       # venv propio de P1v4
export RCA_CODEX_EXE="$ROOT/../tools/codex-0.167.2/x86_64-pc-windows-msvc/bin/codex.exe"   # copia propia de Codex 0.167.2
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
LOG="$ROOT/resultados_p032/progreso.log"
cd "$ROOT"
say() { echo "$(date -Is) $*" >> "$LOG"; }
incomplete() { "$PY" -B scripts/campaign.py --campaign-dir "$1" status | tail -1 | grep -qE "pending|infra_failure|interrupted"; }
say "INICIO CAMPAÑA pid=$$"
for r in 1 2 3; do
  for set in holdout egt12; do
    d="campaign_p032_${set}_r$r"
    say "INICIO CARPETA $d"
    "$PY" -B scripts/campaign.py --campaign-dir "$d" run --allow-model-request 2>&1 | while IFS= read -r line; do say "[$set r$r] $line"; done
    if incomplete "$d"; then
      say "REINTENTO INFRA $d"
      "$PY" -B scripts/campaign.py --campaign-dir "$d" run --allow-model-request --retry-infra 2>&1 | while IFS= read -r line; do say "[$set r$r] $line"; done
    fi
    "$PY" -B analisis/exportar_campana_p032.py >> "$LOG" 2>&1
    say "ESTADO $d $("$PY" -B scripts/campaign.py --campaign-dir "$d" status | tail -1)"
    if incomplete "$d"; then say "DETENIDA: $d tiene trabajos sin terminar (posible cuota agotada)"; exit 1; fi
    say "FIN CARPETA $d"
  done
done
say "FIN CAMPAÑA"
