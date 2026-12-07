# Informe de implementación — núcleo B0 de campaña

## Resultado ejecutivo

Implementadas y verificadas con datos artificiales las ventanas configurables y
el modo campaña. **La aceptación global queda PARCIAL**: se ejecutaron ambas
suites completas, pero esta copia ya fallaba antes de editar por recursos de
prueba ausentes bajo `core/reports/`. No se alcanzó el piso de 786 passed ni se
declara una suite completa verde.

Las 56 pruebas nuevas pasan en modo normal y optimizado. Los recuentos heredados
de fallos, errores y skips permanecen iguales a los de la ejecución previa.

## Estado por requisito

| Punto | Estado | Evidencia ejecutada / limitación |
|---|---|---|
| A1: rango entero 60..3600, ventanas independientes y contiguas | HECHO | Casos 300/300, 120/240, 120/280, 720/720, 60/3600 y 3600/60 válidos; 59, 3601, hueco y solapamiento rechazados |
| A1: ocupación y límite de bins de la fase | HECHO | Pilotos multimodales E2E, cálculo directo de ocupación PRE/POST y rechazo de ocupación rehasheada con denominador 720 incorrecto |
| A1: proyección de manifest del piloto | HECHO | E2E y cuatro rechazos de `PILOT_WINDOWS` por rango/contigüidad |
| A1: búsqueda de constantes y tres bloques | HECHO | Búsqueda antes/después en `src/`; fórmulas originales revisadas y los tres bloques comprobados por fase en E2E |
| A2: permiso legado y bytes de publicación | HECHO | Hashes de los doce archivos capturados antes de editar producción y comprobados después en ambos modos, bajo el harness determinista documentado |
| A2: propósitos nuevos, scope y case-dev | HECHO | Aceptaciones/rechazos, tamaño máximo 64, ids únicos/formato, pertenencia, claves exactas y `data_kind` requerido |
| A2: etiquetas, procedencia, schema y verificador | HECHO | Campaña sin `development_integration`, digest del permiso y exclusión false; desarrollo preservado; publicaciones verificadas; CLI de campaña con guard ejecutado |
| A3: `DEVIATIONS.md` | HECHO | Tabla de archivos/líneas/motivos/pruebas, constantes, bloques, no cambios y única adaptación heredada |
| A3: herramienta SHA-256 | HECHO | Ejecutada sobre el árbol fuente antes de editar; vuelta a ejecutar desde pruebas en ambas suites, con salida JSON ordenada |
| Pruebas nuevas mínimas | HECHO | 56 pruebas nuevas pasan, incluyendo normal y `-O` dentro de las suites completas |
| Suites heredadas y piso 786 passed / 1 skipped | PARCIAL | Ambas suites ejecutadas: 673 passed, 46 failed, 148 errors, 1 skipped por modo; recursos heredados ausentes |
| Cierre: versión y formatos congelados | HECHO | `pyproject.toml` actualizado; prueba de nombre `rca-b0`, versión `0.1.0+campana1` y `VERSION='2.0.0-i5a'` pasa |
| Cierre: changelog e informe en disco | HECHO | `core/CHANGELOG_CAMPANA.md` y este archivo creados |
| Cierre global | PARCIAL | Pendiente una ejecución completamente verde con los recursos heredados originales disponibles |

## Ejecuciones reales

Todas desde `b0_campana/`, con `.venv/Scripts/python.exe`. No se instalaron
dependencias. Los constructores nuevos generan observaciones y registros de
unidades artificiales, sin recurrir a los registros congelados ni a datos reales.

| Ejecución | Passed | Failed | Errors | Skipped | Warnings | Tiempo |
|---|---:|---:|---:|---:|---:|---:|
| Previa, código productivo intacto, suite completa normal | 617 | 46 | 148 | 1 | 2 | 150.87 s |
| Selección inicial: campaña, legado y contratos | 86 | 0 | 0 | 0 | 0 | 6.71 s |
| Selección final de las tres suites nuevas | 56 | 0 | 0 | 0 | 0 | 9.11 s |
| Suite completa final normal | 673 | 46 | 148 | 1 | 2 | 152.72 s |
| Suite completa final optimizada | 673 | 46 | 148 | 1 | 3 | 152.68 s |

Los comandos oficiales ejecutados por `core/tools/run_campaign_checks.py` fueron:

```text
.venv/Scripts/python.exe -m pytest core/tests -q
.venv/Scripts/python.exe -O -m pytest core/tests -q
```

El ejecutor establece `PYTHONDONTWRITEBYTECODE=1` y añade mediante
`PYTEST_ADDOPTS` únicamente ubicación de temporales/caché en `core/` y `--tb=no`.
No cambia selección de pruebas, skips ni expectativas. Ambos procesos retornaron
1. Los comandos, códigos de retorno y nombres de logs están en
`core/campaign_check_results.json`. Los logs íntegros de estas ejecuciones, con
todos los identificadores fallidos, están en:

- `core/campaign_pytest_normal.log`
- `core/campaign_pytest_optimized.log`

La colección previa fue de 812 casos, distinta de los 787 mencionados para el
baseline original en el encargo. Tras añadir 56 casos, se ejecutaron 868. No se
atribuyó el recuento original indicado por el orquestador a una ejecución local
que no se reprodujo.

## Bloqueo heredado identificado antes de editar

La raíz de `core/` no contiene `reports/`. Varias pruebas heredadas requieren:

- `core/reports/P7_units_v1/units_registry.v1.json`
- `core/reports/P7_units_v2/operational_units.v2.json`
- `core/reports/P7_2_A/examples/positive/` y `degraded/`
- `core/reports/P7_3_R/fixtures/test_feasibility.py`

Las unidades ausentes causan errores de setup y fallos en I1, I2, I3, I4, I5-A
y las extensiones de interpretación. También fallan las dos integraciones de
ejemplos Hito-1 y la prueba normativa T01 que carga el archivo ausente.
Estos problemas se observaron en la ejecución previa al primer cambio productivo.

El skip corresponde a privilegios de symlink de Windows (`1314`). Los dos warnings
normales son errores de decodificación de salida de subprocesos de junctions en
pruebas heredadas; `-O` añade el aviso propio de pytest sobre asserts fuera de
módulos de pruebas. No se alteraron esas pruebas.

No se reconstruyó ni se inventó el contenido de una prueba normativa original
ausente. No se accedió a carpetas hermanas para buscarlo. Tampoco se sustituyeron
las expectativas heredadas por otras que permitieran ocultar el bloqueo.

## Archivos cambiados — rutas exactas

### Archivos existentes modificados

1. `core/src/rca_b0/contracts.py`
2. `core/src/rca_b0/metrics.py`
3. `core/src/rca_b0/fact_catalog.py`
4. `core/src/rca_b0/v2/pilot_transport.py`
5. `core/src/rca_b0/v2/pilot_cli.py`
6. `core/src/rca_b0/resources/v2-pilot.schema.json`
7. `core/pyproject.toml`
8. `core/tests/test_contracts.py`

### Archivos nuevos de implementación, pruebas y trazabilidad

9. `core/tests/campaign_support.py`
10. `core/tests/test_campaign.py`
11. `core/tests/test_campaign_legacy.py`
12. `core/tests/campaign_legacy_hashes.json`
13. `core/tests/test_campaign_frozen.py`
14. `core/tools/verify_core_deviation.py`
15. `core/tools/run_campaign_checks.py`
16. `core/DEVIATIONS.md`
17. `core/CHANGELOG_CAMPANA.md`
18. `core/INFORME_core_campana.md`

### Registros generados de las suites

19. `core/campaign_pytest_normal.log`
20. `core/campaign_pytest_optimized.log`
21. `core/campaign_check_results.json`

Hay además salidas sintéticas de ejecución en `core/.legacy_capture/`,
`core/.pytest_tmp_baseline/`, `core/.pytest_tmp_campaign/`,
`core/.pytest_tmp_campaign2/`, `core/.pytest_tmp_normal/`,
`core/.pytest_tmp_optimized/` y `core/.pytest_cache/`; no son entradas reales.

## Adaptación heredada

Solo `core/tests/test_contracts.py::test_contract_semantics[duration]`, línea 63:
el final 719 pasa a 59 para mantener una duración fuera del contrato. Las otras
ramas parametrizadas y todas las demás pruebas heredadas permanecen sin cambios.
La razón y la particularidad del hueco implícito del ejemplo original figuran en
`DEVIATIONS.md`.

## Integridad numérica y compatibilidad

Se capturaron SHA-256 antes de los cambios para los diez archivos protegidos de
`tests/test_campaign_frozen.py`; pasan las comprobaciones byte a byte en ambas
suites. Incluyen detectores, observaciones, ranking, agregación, diagnóstico,
export, modelos/políticas y todo `v2/pilot_engine.py`, por lo que `configuration()`
no fue modificado. No se cambió ningún umbral ni `WEIGHTS`.

El permiso legado sigue serializándose con once claves. Se capturó la publicación
sintética 720/720 antes de editar, se verificó y se guardaron sus doce hashes en
la fixture JSON. El harness congela telemetría y ubicación de autorización antes
de serializar; las pruebas comparan los bytes publicados sin posprocesarlos.
Esta garantía se limita al caso y al entorno probados, no sustituye la suite
heredada bloqueada. El paquete público de evidencias conserva su formato sin
envelope, tal como exige el contrato congelado.

La herramienta de trazabilidad se puede ejecutar así:

```text
.venv/Scripts/python.exe -B core/tools/verify_core_deviation.py core/src/rca_b0
```

No requiere baseline, red, descubrimiento externo ni importación del motor.

## Pendientes y puntos no acreditados

1. **Pendiente:** disponer en esta copia de los recursos originales de pruebas
   bajo `core/reports/` y repetir ambas suites completas hasta resolver sus fallos.
   El piso de aceptación indicado no está satisfecho.
2. **No acreditado:** equivalencia de todas las pruebas heredadas que no pudieron
   pasar su setup. La integridad por hashes y los pilotos nuevos no permiten
   declarar esas pruebas como pasadas.
3. **No ejecutado:** comparación global del árbol contra un baseline externo por
   el orquestador. Se entrega la herramienta requerida; se comprobaron localmente
   los diez archivos protegidos con hashes previos de esta copia.
4. **No realizado:** instalación/reinstalación del paquete. Se cambió la versión
   en `pyproject.toml`, como se pidió, sin `pip install`; no se afirma haber
   actualizado los metadatos de una distribución previamente instalada.

No se ejecutó ningún caso real de campaña, no se usó clúster ni red, no se leyó
`.env`, ni se leyeron/escribieron las carpetas excluidas del encargo.
