# Diagnóstico de Causa Raíz (RCA) Multimodal en Microservicios con Agentes LLM

Repositorio oficial de código, datos experimentales, sellos de congelamiento y resultados reproducibles de la tesis sobre **Diagnóstico de Causa Raíz (RCA) en arquitecturas de microservicios (Online Boutique / Kubernetes)** comparando cuatro enfoques bajo condiciones controladas, ciegas y preregistradas:

1. **`B0` (`b0_mm 1.2.0`) — Baseline determinista multimodal:** motor de reglas fijas sin LLM sobre métricas, logs, eventos de Kubernetes, trazas y topología (`b0_campana/`).
2. **`B1` — Agente único con LLM:** un solo agente Codex (`gpt-6-luna`, razonamiento `high`) que consulta las cuatro fuentes observacionales mediante un servidor MCP aislado con validación estricta de citas (`agentes_v2_luna/`).
3. **`P1` (`p1-0.3.2` congelado) — Arquitectura multiagente por fuente (1 pasada):** especialistas aislados por fuente (`metrics`, `logs`, `traces`, `k8s`) que escriben en un *pool* sellado y un correlacionador (`rca`) que emite el diagnóstico final (`agentes_v2_luna/`).
4. **`P1v4` (`p1-0.4.0`) — Protocolo centralizado de consultas entre agentes:** extiende `P1` permitiendo al `rca` formular hasta 2 rondas de consultas tipadas, ciegas (orden de hipótesis A/B barajado con semilla) y con predicciones contrastables hacia los especialistas en sesiones nuevas (`<rol>.r<n>`), evaluado contra condición de control de segunda pasada sin respuestas (`P1v4/`).

---

## Estructura del repositorio

```text
.
├── setup.ps1                     # Configuración automática post-clonado (datasets, venvs y Codex 0.167.2)
├── verify.ps1                    # Verificación de sellos SHA-256 y ejecución de todas las suites pytest
├── datasets/                     # Copia única deduplicada de los datasets de evaluación
│   ├── fixtures_rcaeval/         # 36 casos del benchmark externo RCAEval (RE2-OB: case-0001..0036)
│   ├── fixtures_propios_v4/      # 29 casos propios limpios recolectados en Kubernetes (case-2001..2029)
│   └── fixtures_reales/          # Casos de humo/desarrollo usados por las suites de pruebas offline
├── microservices-demo/           # Aplicación del clúster (Online Boutique v0.10.4, código, manifiestos y ARQUITECTURA_KUBERNETES.md)
├── infra/                        # Manifiestos K8s instrumentados + valores Helm de Prometheus/Loki/Alloy/Jaeger/Chaos Mesh (ver infra/README.md)
├── exportador/                   # Exportador anónimo de incidentes rca_exporter v0.3.1 (con modo --dry-run)
├── ejecutor_campana/             # Orquestador de inyección de fallos, restauración e higiene de ventanas v0.4.1
├── b0_campana/                   # Baseline determinista multimodal B0 (b0_mm 1.2.0), sellos FREEZE y resultados_b0
├── agentes_v2_luna/              # B1 y P1 congelado (p1-0.3.2), sellos CONGELAMIENTO_p1-0.3.2* y resultados_p032
├── P1v4/                         # P1 con protocolo de consultas (p1-0.4.0), sellos CONGELAMIENTO_p1-0.4.0* y resultados_p040
├── auditoria_propios_v4/         # Auditoría ciega previa del dataset de 29 casos propios
├── campana_propios29/            # Lanzador sellado, reintentos y script de evaluación conjunta de los 29 casos propios
└── resultados_propios29/         # Evaluación final (B1 vs P1 0.3.2 vs P1v4), CSVs, figuras y comparacion_propios29.ipynb
```

> **Nota sobre archivos excluidos por diseño:** no se incluyen credenciales (`.env`), entornos virtuales locales (`.venv*`) ni el binario externo `codex.exe` (351 MB, superior al límite de 100 MB de GitHub). El script `.\setup.ps1` reconstruye los entornos e instala exactamente `@openai/codex@0.167.2`.

---

## 1. Requisitos previos

- **Sistema operativo:** Windows 10/11 x64 con PowerShell 5.1+ (los controles de proceso y sandboxing de Codex usan Windows Job Objects).
- **Python:** Python `3.12` (recomendado; compatible con `3.11`–`3.13`).
- **Node.js y npm:** requerido únicamente para que `setup.ps1` descargue `@openai/codex@0.167.2` (y una sesión autenticada de Codex / ChatGPT si se desean lanzar nuevas inferencias con modelo real).
- *(Opcional, solo para recolectar nuevos casos en vivo)*: Docker Desktop con Kubernetes habilitado, `kubectl` y `helm`.

---

## 2. Descargar, configurar y verificar (inicio rápido)

Abra PowerShell en la raíz del repositorio clonado y ejecute:

```powershell
# 1. Clonar el repositorio
git clone <URL_DEL_REPOSITORIO> Tesis_pr_final
cd Tesis_pr_final

# 2. Configurar despliegue de datasets, entornos virtuales Python y Codex CLI 0.167.2
powershell -ExecutionPolicy Bypass -File .\setup.ps1

# 3. Verificar integridad criptográfica (SHA-256) y correr todas las pruebas offline (0 tokens)
powershell -ExecutionPolicy Bypass -File .\verify.ps1
```

`.\verify.ps1` comprueba byte a byte las cadenas de sellos (`CONGELAMIENTO_p1-0.3.2*.json`, `CONGELAMIENTO_p1-0.4.0*.json` y `FREEZE_B0_v3.json`) y ejecuta las suites `pytest` de `exportador`, `ejecutor_campana`, `b0_campana`, `agentes_v2_luna` y `P1v4` bloqueando el acceso a red.

---

## 3. Cómo ejecutar cada método

### 3.1 Baseline determinista `B0` (`b0_mm 1.2.0`, sin LLM)

Ejecuta los 5 pasos deterministas (`convert` → `pilot` → `k8s` → `combine` → `mm`) sobre casos del exportador:

```powershell
$b0Py = ".\b0_campana\.venv\Scripts\python.exe"

# Paso 1-4 orquestados por b0_drive sobre un caso (ej. case-2001)
& $b0Py -B -m b0_drive run `
  --mode dev `
  --cases-root .\datasets\fixtures_propios_v4 `
  --work-root .\b0_campana\work_demo `
  --cases case-2001

# Paso 5: diagnóstico multimodal final con desempate secundario (b0_mm 1.2.0)
& $b0Py -B -m b0_mm batch `
  --run-dir .\b0_campana\work_demo `
  --cases-dir .\datasets\fixtures_propios_v4 `
  --out-dir .\b0_campana\work_demo\diagnoses_mm
```

Documentación detallada del flujo en [`b0_campana/BASELINE_B0_CONSOLIDADO.md`](b0_campana/BASELINE_B0_CONSOLIDADO.md).

---

### 3.2 Agente único `B1` y Multiagente de 1 pasada `P1` (`p1-0.3.2` congelado)

Si va a ejecutar inferencia real con modelo (consume cuota), autentíquese una vez en Codex (`.\codex-0.167.2\node_modules\.bin\codex.cmd login`). Para preparar e inspeccionar el plan sin gastar modelo se usan `prepare` y `plan`:

```powershell
$py032 = ".\agentes_v2_luna\agentesGPT\.venv-native\Scripts\python.exe"
$codex032 = ".\codex-0.167.2\node_modules\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc\bin\codex.exe"

# --- B1 (agente único) ---
& $py032 -B .\agentes_v2_luna\agentesGPT\bootstrap.py prepare `
  .\agentes_v2_luna\fixtures_propios_v4\case-2001 `
  --out .\agentes_v2_luna\agentesGPT\prepared\b1-case-2001 `
  --case-id case-2001

# Ver plan y controles sin consumir modelo:
& $py032 -B .\agentes_v2_luna\agentesGPT\bootstrap.py plan `
  .\agentes_v2_luna\agentesGPT\prepared\b1-case-2001

# Ejecutar inferencia real con Codex (consume cuota):
& $py032 -B .\agentes_v2_luna\agentesGPT\bootstrap.py run `
  .\agentes_v2_luna\agentesGPT\prepared\b1-case-2001 `
  --codex-exe $codex032

# --- P1 p1-0.3.2 (especialistas por fuente + correlacionador en 1 pasada) ---
& $py032 -B .\agentes_v2_luna\agentesGPT\bootstrap_p1.py prepare `
  .\agentes_v2_luna\fixtures_propios_v4\case-2001 `
  --out .\agentes_v2_luna\agentesGPT\prepared\p1-case-2001 `
  --case-id case-2001

& $py032 -B .\agentes_v2_luna\agentesGPT\bootstrap_p1.py run `
  .\agentes_v2_luna\agentesGPT\prepared\p1-case-2001 `
  --codex-exe $codex032
```

---

### 3.3 Multiagente con protocolo de consultas `P1v4` (`p1-0.4.0`)

`P1v4` ejecuta la ronda 0 igual que `p1-0.3.2` y habilita hasta 2 rondas de consultas estructuradas y ciegas (`max 3` consultas por ronda) entre `rca` y especialistas (`<esp>.r1`, `<esp>.r2`), dejando la bitácora auditable en `artifacts/consultas.json`:

```powershell
$py040 = ".\P1v4\agentesGPT\.venv-native\Scripts\python.exe"
$codex040 = ".\P1v4\tools\codex-0.167.2\x86_64-pc-windows-msvc\bin\codex.exe"

# Preparar caso en P1v4
& $py040 -B .\P1v4\agentesGPT\bootstrap_p1.py prepare `
  .\P1v4\fixtures_propios_v4\case-2001 `
  --out .\P1v4\agentesGPT\prepared\p1v4-case-2001 `
  --case-id case-2001

# Inspeccionar plan sin gastar modelo
& $py040 -B .\P1v4\agentesGPT\bootstrap_p1.py plan `
  .\P1v4\agentesGPT\prepared\p1v4-case-2001

# Ejecutar caso completo con rondas de consulta (consume cuota)
& $py040 -B .\P1v4\agentesGPT\bootstrap_p1.py run `
  .\P1v4\agentesGPT\prepared\p1v4-case-2001 `
  --codex-exe $codex040
```

Diseño completo del protocolo y fundamentación teórica en [`P1v4/agentesGPT/docs/PLAN_P040.md`](P1v4/agentesGPT/docs/PLAN_P040.md).

---

### 3.4 Exportador de casos y ejecutor de fallos en Kubernetes

El exportador puede probarse en cualquier equipo sin clúster mediante `--dry-run`:

```powershell
python -B -m rca_exporter --dry-run `
  --case-id case-0000 `
  --t-inject 2030-01-01T00:10:00Z `
  --pre-seconds 120 --post-seconds 120 `
  --topology-file .\exportador\fixtures\topologia-ejemplo.txt `
  --allow-unknown-window-cleanliness `
  --output-dir .\exportador\runs_synthetic
```

*(Ejecutar desde `.\exportador` o con `PYTHONPATH=.\exportador`).* Para levantar el clúster Kubernetes completo (Online Boutique `microservices-demo` + Prometheus + Loki + Alloy + Jaeger + Chaos Mesh) e inyectar fallos reales, consulte [`infra/README.md`](infra/README.md), [`microservices-demo/ARQUITECTURA_KUBERNETES.md`](microservices-demo/ARQUITECTURA_KUBERNETES.md), [`exportador/README.md`](exportador/README.md) y [`ejecutor_campana/README.md`](ejecutor_campana/README.md).

---

## 4. Resultados experimentales e informes para la defensa

Todos los resultados preregistrados, tablas, intervalos bootstrap y gráficas están listos para inspección y reejecución:

| Experimento | Informe principal | Datos y cuadernos reproducibles |
|---|---|---|
| **Baseline `B0` (`b0_mm 1.2.0`)** en 29 casos propios y 12 RCAEval | [`b0_campana/BASELINE_B0_CONSOLIDADO.md`](b0_campana/BASELINE_B0_CONSOLIDADO.md) | [`b0_campana/resultados_b0/`](b0_campana/resultados_b0/) y [`b0_campana/resultados_rcaeval/`](b0_campana/resultados_rcaeval/) |
| **`B1` vs `P1 (p1-0.3.2)`** en RCAEval (36 casos × 3 rep.) | [`agentes_v2_luna/archivo_resultados/LEEME.md`](agentes_v2_luna/archivo_resultados/LEEME.md) | [`agentes_v2_luna/agentesGPT/resultados_p032/`](agentes_v2_luna/agentesGPT/resultados_p032/) |
| **`B1` vs `P1v4 (p1-0.4.0)`** en Holdout RCAEval (24 casos × 2 rep.) | [`P1v4/agentesGPT/resultados_p040/evaluacion/INFORME_EVALUACION_P040.md`](P1v4/agentesGPT/resultados_p040/evaluacion/INFORME_EVALUACION_P040.md) | [`P1v4/agentesGPT/docs/PREREGISTRO_P040.md`](P1v4/agentesGPT/docs/PREREGISTRO_P040.md) |
| **Comparación final `B1` vs `P1 (0.3.2)` vs `P1v4 (0.4.0)`** en 29 casos propios limpios (2 rep.) | [`resultados_propios29/INFORME_EVALUACION_PROPIOS29.md`](resultados_propios29/INFORME_EVALUACION_PROPIOS29.md) | [`resultados_propios29/comparacion_propios29.ipynb`](resultados_propios29/comparacion_propios29.ipynb) |

Para abrir y reejecutar el cuaderno comparativo final (autocontenido sobre los CSV de `resultados_propios29/`):

```powershell
jupyter notebook .\resultados_propios29\comparacion_propios29.ipynb
```
