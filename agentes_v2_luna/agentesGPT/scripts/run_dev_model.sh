#!/bin/bash
# uso: run_dev_model.sh terra|luna   (P1 y luego B1; reanudable; se detiene si falla la infraestructura)
cd "$(dirname "$0")/.."
PY="C:/Users/JPbau/Documents/Ultimo Semestre/Tesis/agentes/agentesGPT/.venv-native/Scripts/python.exe"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
T=$1
"$PY" -B scripts/use_release.py $T || exit 1
for M in p1 b1; do
  "$PY" -B scripts/campaign.py --campaign-dir campaign_v2_dev_$T run --only $M --results-dir "$PWD/resultados_v2_dev/$T/$M" --allow-model-request --retry-infra || { echo "DETENIDO en $M (código $?)"; exit 3; }
done
echo "COMPLETO $T"
