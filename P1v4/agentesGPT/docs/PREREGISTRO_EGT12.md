# Preregistro: calidad de la evidencia de B1 y P1 en los 12 casos con Evidence Ground Truth

Escrito el 2026-11-30, antes de lanzar cualquier corrida de B1 o P1 sobre estos casos.

## Objetivo
Medir si los diagnósticos de B1 y P1 están bien sustentados, comparando sus citas con la Evidence Ground
Truth (EGT) anotada para estos casos. Complementa el holdout de 24 casos (`PREREGISTRO_RCAEVAL_HOLDOUT.md`),
que no tiene EGT.

## Casos
- 12 casos RCAEval de Online Boutique: case-0001..case-0012 de `rca_blind_runs`, que corresponden a la
  repetición 1 de 3 servicios (checkoutservice, currencyservice, productcatalogservice) × 4 fallas
  (cpu, mem, delay, loss).
- Entradas: solo el manifiesto neutro y los 3 parquet (métricas, logs y trazas). Se copiaron a
  `fixtures_rcaeval_raw/` y se convirtieron con `scripts/convert_rcaeval.py` a `fixtures_rcaeval/`.
  Los hashes están en `campaign_egt12_luna/cases.lock.json`.
- La EGT vive en `resultados_egt_12_casos/evaluator_private/case-XXXX_egt_final_v1.0.json` (v1.0, `final`;
  hashes en `MANIFEST_EGT_FINAL_v1.0.json`). Los agentes no tienen acceso a ella, y el operador no la usa
  hasta cerrar ambas campañas.
- Advertencia: la EGT se anotó sobre estos casos y B0 los usó durante su diseño. No consta si alguna versión
  de B1 o P1 se ajustó mirándolos; los casos de desarrollo de P1 fueron case-2001..2029, del exportador
  propio. Este punto se declara como limitación.

## Métodos
- B1 y P1 `p1-0.3.1`, con la variante de datos RCAEval de `CONGELAMIENTO_p1-0.3.1-rcaeval.json`, sin
  cambios en prompts, código ni esquemas. Desde ese congelamiento solo cambiaron:
  - la lista de casos autorizados en las cuatro políticas de release (se añadieron estos 12 hashes);
  - los dos tests que comprueban esa lista.
- Modelo `gpt-6-luna`, razonamiento `high`, Codex 0.167.2, una repetición. Plan con la semilla 20261130.
- Mismas reglas de ejecución que el holdout:
  - un fallo de infraestructura se repite;
  - un fallo de calidad no se repite y cuenta como fallo.

## Evaluación
Unidad: las evidencias citadas por el **primer sospechoso** del ranking (decisión del usuario, 2026-11-30).

**Emparejamiento de citas con la EGT**, por fuente, entidad y señal:
- **Métricas:** nombre de serie idéntico (`checkoutservice_cpu`); `frontendservice` equivale a `frontend`.
- **Trazas:** operación o arista equivalente (p. ej. `checkoutservice_to_paymentservice/Charge` ↔ arista
  checkoutservice→paymentservice, operación Charge; `hipstershop.CheckoutService/PlaceOrder` ↔ operación
  PlaceOrder en checkoutservice). Las señales `…/status_observed` emparejan con una evidencia de traza de la
  misma operación y arista cuyos conteos por código de estado se citaron.
- **Logs:** por entidad y plantilla de mensaje. Las señales globales (`online-boutique`) solo emparejan con
  evidencias globales equivalentes.
- Si una cita empareja con varias anotaciones, se toma la de mayor categoría
  (Required > Supporting > Non-diagnostic).
- Las reglas de emparejamiento se escriben y se prueban sobre la EGT y las salidas sin mirar la
  verdad de servicio; cada cita queda en una tabla auditable.

**Métricas por caso, promediadas sobre los 12 casos:**
- **Evidence Precision:** citas del primer sospechoso emparejadas con una anotación Required o Supporting /
  total de citas del primer sospechoso.
  - Estricta (primaria): una cita sin pareja en la EGT cuenta como no pertinente.
  - Variante: se excluyen del denominador las citas sin pareja.
  - Un diagnóstico rechazado cuenta como precisión 0.
- **Evidence Recall:** anotaciones Required de la EGT que fueron citadas / anotaciones Required de la EGT.
  - case-0010 tiene 5 anotaciones Required que son candidatas de un requisito que la propia EGT declara
    no satisfecho. Se reporta tal como está (primaria) y también con la convención de case-0004 (sin
    Required individuales), excluyéndolo del promedio de recall.
- **Groundedness**, por afirmación del primer sospechoso (servicio y tipo de falla). La afirmación está
  fundamentada si:
  1. cita al menos una evidencia observada sobre ese mismo servicio (el validador garantiza que toda
     cita aceptada fue entregada por una herramienta);
  2. si su tipo de falla no es `unknown`, cita al menos una evidencia de una señal compatible: cpu con
     `_cpu`, memory con `_mem`, network_delay con latencia o duración, y network_loss con errores o
     códigos de estado.
- Secundarias: Top-1 y Top-3 del servicio, tipo de falla y tokens, como en el holdout.

Con 12 casos y una repetición, diferencias de 1 a 2 casos no se distinguen del ruido.
