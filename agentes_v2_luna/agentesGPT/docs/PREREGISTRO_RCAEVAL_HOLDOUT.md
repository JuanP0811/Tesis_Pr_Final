# Preregistro: evaluación final B1 vs P1 en el holdout RCAEval (24 casos)

Escrito el 2026-11-29, antes de lanzar cualquier corrida sobre estos casos y sin abrir la Ground Truth.

## Objetivo
Comparar B1 (agente único) con P1 (especialistas metrics, logs, traces y k8s, más el correlacionador `rca`)
en datos no usados para desarrollar ninguno de los dos. Los 29 casos dev (case-2001..2029) fueron
exploratorios y tienen fuga por ajuste; sus cifras no son el resultado final.

## Casos
- 24 casos de RCAEval para Online Boutique: case-0013..case-0036 (carpeta `reps_egt_rcaeval`).
- Fuentes: métricas, logs y trazas. No hay estado de Kubernetes ni tabla de IPs.
- La Ground Truth vive en la carpeta privada del holdout. Ni el operador ni los agentes la abren
  durante la campaña. Según el usuario, ninguna versión de B1 ni de P1 se ajustó mirando estos casos;
  B0 y otros métodos sí los usaron antes.
- Hash de cada caso convertido: `campaign_rcaeval_holdout_luna/cases.lock.json`.

## Métodos congelados
- B1 y P1 `p1-0.3.1`, con los prompts, el código y los esquemas del congelamiento
  `CONGELAMIENTO_p1-0.3.1.json` del 29-nov-2026.
- Modelo `gpt-6-luna`, razonamiento `high`, Codex 0.167.2. Una sola repetición por caso y método.
- Orden: plan con la semilla 20261129, con B1 y P1 entrelazados caso a caso.

## Adaptaciones al conjunto de datos (capa de datos, no de razonamiento)
Se fijaron antes de ver ningún resultado y son iguales para los 24 casos:
1. **Conversión:** `scripts/convert_rcaeval.py` convierte el parquet a `offline_case.json`. Reutiliza
   sin cambios `agent_runtime/offline_source.py`; los logs se precomputan para que las sesiones solo
   lean el snapshot. Es equivalente al backend original: 208 consultas idénticas en 3 casos.
2. **Entidades Istio:** `InboundPassthroughClusterIpv4` y `PassthroughCluster` se tipan como "other".
   Siguen siendo consultables, pero no son candidatas.
3. **Descripciones de herramientas:** `query_metrics`, `query_logs`, `get_k8s_state` y `resolve_ip`
   describen lo que este dataset contiene. Las ven B1 y P1 por igual.
4. **Prompt del especialista de metrics:** la variante `role-metrics.rcaeval.md` cambia solo la sección
   "Qué puede y qué no puede ver tu fuente". Los demás prompts de P1 y el de B1 no cambian.
5. **Kubernetes:** el especialista k8s de P1 corre igual. Su fuente responde "no recolectado" y su prompt
   no cambia. La nota de contexto del caso indica que no hay Kubernetes.
6. **Ruta del exportador propio:** no cambia. Los snapshots de los 29 casos dev y los prompts de P1
   coinciden con los usados en la campaña v3.1.

## Reglas de ejecución
- Un fallo de infraestructura se puede repetir en una carpeta nueva (`--retry-infra`).
- Un fallo de calidad (salida rechazada por el finalizador) no se repite y cuenta como fallo.
- No se cambian prompts, código ni política entre trabajos. Si algo obliga a cambiarlos, la campaña
  se detiene y se declara.

## Evaluación (después de cerrar ambas campañas)
- **Primarias:**
  - Top-1 y Top-3 del servicio raíz, por caso, contando los rechazos como fallo.
  - Calidad de la evidencia del primer puesto:
    - cita alguna evidencia del servicio verdadero;
    - pertinencia en los aciertos (proporción de citas sobre el servicio diagnosticado);
    - proporción de interpretaciones directas;
    - citas promedio.
- **Secundarias:**
  - tipo de falla correcto cuando el servicio es correcto;
  - Top-1 según el ranking crudo, aunque el finalizador lo rechace;
  - abstenciones;
  - tokens.
- **Equivalencia de nombres:** `frontendservice` (nombre en trazas) equivale a `frontend`
  (métricas y logs). Se fija ahora porque es el mismo servicio con dos nombres en el dataset.
- Con una sola repetición y 24 casos, diferencias de 1 a 3 casos no se distinguen del ruido; se
  reportan como tales.
