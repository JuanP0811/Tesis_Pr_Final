#!/usr/bin/env bash
# Congelamiento p1-0.3.2: inspección del catálogo nativo (debug prompt-input, sin inferencia) de B1 y de los
# cinco roles de P1, en un caso RCAEval y en uno del exportador propio.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"          # P1v4/agentesGPT, resuelto desde este script
PY="$ROOT/.venv-native/Scripts/python.exe"                       # venv propio de P1v4
export RCA_CODEX_EXE="$ROOT/../tools/codex-0.167.2/x86_64-pc-windows-msvc/bin/codex.exe"   # copia propia de Codex 0.167.2
OUT="$ROOT/local-validation/p032-native"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
cd "$ROOT"; mkdir -p "$OUT/logs"
for job in "../fixtures_rcaeval/case-0001 case-0001" "../fixtures_reales/case-2001 case-2001"; do
  set -- $job; case_dir="$(cd "$ROOT/$1" && pwd -W)"; cid=$2
  b1="$OUT/b1-$cid"; p1="$OUT/p1-$cid"
  "$PY" -B bootstrap.py prepare "$case_dir" --out "$b1" --case-id "$cid" --model gpt-6-luna --reasoning-effort high > "$OUT/logs/b1-$cid.prepare" 2>&1
  "$PY" -B bootstrap.py stage-launch "$b1" > "$OUT/logs/b1-$cid.stage" 2>&1
  "$PY" -B scripts/inspect_native_catalog.py "$b1" > "$OUT/logs/b1-$cid.inspect" 2>&1; echo "b1 $cid inspección=$?"
  "$PY" -B bootstrap_p1.py prepare "$case_dir" --out "$p1" --case-id "$cid" --model gpt-6-luna --reasoning-effort high > "$OUT/logs/p1-$cid.prepare" 2>&1
  for role in metrics logs traces k8s rca; do
    "$PY" -B bootstrap_p1.py stage-launch "$p1" --role $role > "$OUT/logs/p1-$cid-$role.stage" 2>&1
    "$PY" -B scripts/inspect_native_catalog_p1.py "$p1" --role $role > "$OUT/logs/p1-$cid-$role.inspect" 2>&1; echo "p1 $cid $role inspección=$?"
  done
done
