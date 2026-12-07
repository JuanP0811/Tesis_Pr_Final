# Informe de entrega: b0_pipeline 1.1.0

## Resultado y cambios

Se actualizó exclusivamente `pipeline/` para publicar **un solo B0**, método `b0`, con motor MM y flujo `drive → mm → official`. El diagnóstico K8s separado y la precedencia temporal DTF salen del flujo. `diagnose` permanece como biblioteca auxiliar (`diagnose_lib`) importada por MM y protegida por el congelado.

El resumen sustituye `counts` por `b0` (conteos del aggregate MM) y `ablation_reference`: `metrics_only` y `metrics_plus_k8s`, obtenidas de las predicciones intermedias del driver, con la nota fija «referencia de ablación; no es una versión de B0». No se emiten otros productos oficiales.

El congelado usa ahora las fuentes de pipeline/diagnose/MM, sus tres perfiles, la única topología de MM y los tres archivos base/reglas/anexo. Ya no incluye código/topología DTF ni los freezes retirados. `freeze.py` conserva su implementación genérica: su alcance cambia a través del perfil único. No se sobrescribió ni se creó el congelado histórico de la raíz.

## Matriz de cumplimiento

HECHO indica implementación e inspección o prueba simulada ejecutada; no implica ejecución científica real.

| Apartado 1.1.0 | Estado | Evidencia ejecutada / alcance |
|---|---|---|
| A1 Perfil | HECHO | Versión 1.1.0, orden literal de tres pasos, método `b0`, outputs, versiones y hash canónico comprobados. `diagnose_lib` sustituye a la capa ejecutable; perfil sin DTF. |
| A2 Ejecución | HECHO | Argumentos reales exactos y dos llamadas simuladas, únicamente driver y MM; `official` local. Ausencia de directorios de capas retiradas, fail-fast de drive/MM/official, sin reintento ni borrado. |
| A3 Resumen | HECHO | `b0` con diagnosed/localized_only/abstained; referencias con nota y conteos independientes. Sin `counts` superior ni cadenas retiradas en resumen/log. Versiones exactamente core/k8s/convert/combine/drive/diagnose_lib/mm/pipeline. Determinismo byte a byte, silencio y hashes de streams. |
| A4 Congelado | HECHO | Create/verify y create-only sobre copia temporal. Alcance exacto de archivos; cambios en pipeline, diagnose, MM, topología y archivos auxiliares detectados. Entradas retiradas presentes y alteradas en copia no afectan verify. Fallo base impide crear y hace fallar verify. Congelado histórico sintético no sobrescribible. |
| A5 Oficial | HECHO | Layout y formato conservados, índice ordenado con hashes y sin nombres antiguos, normalización de identidad a `b0`, create-only y MISSING_RESULT. Fuentes originales MM conservadas. |
| A6 Documentación y versión | HECHO | README actualizado: entradas, A/F/T/D, tipos, bandas sin desempate, freeze → verify → run, alcance y limitaciones. Falso positivo de latencia comunicado y exclusión de precedencia temporal declarados. CHANGELOG 1.1.0 y `__version__` comprobado. |
| Restricciones originales / CLI | HECHO | Inspección AST y textual: sin red, shell ni lectura de archivos privados; subprocess solo en frontera permitida. Campaña exige freeze y rechaza --cases; work válido; código CLI 2 para FAILED/PARTIAL. Solo biblioteca estándar y temporales locales. |
| Pruebas completas | HECHO | Comando oficial desde pipeline: 26 pruebas, 5.620 s, OK, exit 0. |
| Integridad de otros paquetes | HECHO | 185 fuentes `.py`; manifiesto SHA-256 idéntico antes/después de los cambios y también comparación interna antes/después de toda la suite. |
| Informe de cierre | HECHO | Este archivo registra evidencia, cambios, pendientes y decisiones. |
| Campaña / integración con datos reales | NO HECHO | Solo pasos simulados y auxiliares sintéticos, como se pidió. |
| Freeze real de entrega / verificación base real | NO HECHO | La suite simula la verificación base. El investigador debe crear un nuevo freeze con nombre distinto antes de evaluar. |

## Pruebas realmente ejecutadas

Desde `pipeline/`, con el intérprete del proyecto y bytecode deshabilitado:

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v

Ran 26 tests in 5.620s

OK
```

Se ejecutó una vez la suite completa tras los cambios de código y tests de esta entrega; las 26 pruebas pasaron en esa ejecución. Las alteraciones múltiples dentro de un test son subpruebas, no se suman artificialmente al recuento.

Cobertura adicional respecto de 1.0.0:

- Orden literal drive/MM/official, dos subprocesos exactos y ninguna salida separada de las capas retiradas.
- Referencias con conteos diferentes entre métricas y métricas más Kubernetes; solo tres resultados oficiales para tres casos simulados.
- Resumen y log sin identificadores de productos antiguos; índice también sin ellos. Resultados oficiales identificados como `b0`, sin modificar los resultados originales del motor.
- FAILED de MM con failed_cases simultáneos; se conservan fallos declarados y no se publica official. Fallo de official conserva resultados MM. PARTIAL por aggregate y resultado ausente sigue probado.
- Inventario exacto del congelado y exclusiones, aunque los archivos retirados existan y cambien en la copia temporal.
- Create-only del nombre histórico sobre archivo sintético, sin llamar al verificador ni sobrescribirlo.

Los árboles se crean mediante `tempfile.mkdtemp(dir=TMP)` bajo `pipeline/tests/_tmp/`, con fuentes copiadas y auxiliares sintéticos; solo allí se alteran fuentes protegidas para probar detección. Tras la suite se inspeccionó ese directorio: contiene únicamente `.gitkeep`.

## Integridad de paquetes protegidos

Antes de editar y después de ejecutar la suite se calculó, con `.venv/Scripts/python.exe -B` y biblioteca estándar, el SHA-256 individual de cada `.py` de `core/`, `rca_k8s/`, `convert/`, `combine/`, `drive/`, `diagnose/`, `dtf/` y `mm/`. El manifiesto ordenado de rutas relativas y hashes se serializó como JSON canónico y se hasheó:

```text
Archivos antes:  185
Archivos después: 185
SHA-256 antes:   133a6abb918ba77b2047af079d3be2903c00b6e1cb59a2388b4d7306235d82f7
SHA-256 después: 133a6abb918ba77b2047af079d3be2903c00b6e1cb59a2388b4d7306235d82f7
```

Además, `setUpModule`/`tearDownModule` compararon los diccionarios completos de hashes antes/después de toda la suite y pasaron. Todas las escrituras de la entrega y de las simulaciones estuvieron dentro de `pipeline/`.

## Archivos modificados (rutas desde la raíz)

1. `pipeline/b0_pipeline/__init__.py`
2. `pipeline/b0_pipeline/profile.py`
3. `pipeline/b0_pipeline/steps.py`
4. `pipeline/b0_pipeline/runner.py`
5. `pipeline/b0_pipeline/official.py`
6. `pipeline/tests/test_pipeline.py`
7. `pipeline/README.md`
8. `pipeline/CHANGELOG.md`
9. `pipeline/INFORME_pipeline.md`

No se añadieron archivos persistentes nuevos. `freeze.py`, `cli.py` y `__main__.py` mantienen su implementación; el perfil actualizado gobierna el alcance del congelado.

## Decisiones, dudas y pendientes

1. **Identidad oficial:** A5 conserva el formato. Para cumplir A1, se mantiene la clave `b0_variant` del resultado si existe y se publica con valor `b0`; el resto del contenido se conserva y se añade execution_id. El archivo original de MM permanece intacto. El índice no necesita ningún campo de variante.
2. **Módulo ejecutable y registros:** el subproceso usa el módulo real existente. Los argumentos registrados representan ese módulo como `<MODULE:mm>`, marcador reversible a través de `packages.mm` del perfil, para que el nombre interno no aparezca en resumen/log como producto. Las rutas de código del inventario de freeze necesariamente conservan el nombre real del paquete.
3. **Estructura de ablación:** la nota fija se guarda una sola vez en `ablation_reference.note`; los otros dos miembros contienen solo los tres conteos solicitados. No se altera el driver ni sus variantes internas.
4. **FAILED frente a PARTIAL:** se conserva la precedencia original: cualquier exit no cero detiene con FAILED y exit 2, aunque el aggregate también declare failed_cases. PARTIAL se usa cuando los hijos devolvieron cero pero hay casos fallidos declarados o faltan resultados oficiales. Ambos comportamientos están probados; no se continúa tras un hijo fallido.
5. **Limitación de latencia:** el dato de 1/15 aristas, +1,6 ms p90, p50 casi sin cambio y ~55 llamadas procede de la instrucción del investigador. Se documentó sin consultar casos reales ni intentar corregir las reglas. No es evidencia científica nueva obtenida por esta suite.
6. **Congelado histórico:** el archivo real `FREEZE_B0.json` no se editó ni se recreó. La prueba create-only usa un archivo del mismo nombre exclusivamente en el árbol temporal. El procedimiento del README propone un nombre nuevo para 1.1.0.
7. **Pendiente del investigador:** crear y verificar un freeze real nuevo antes de evaluar y ejecutar la campaña autorizada. Esta entrega no verificó el estado del freeze base real ni produjo resultados científicos.
8. **Alcance:** no se cubren datos de entrada, dependencias del entorno completo ni integración con el evaluador online de agentes, que necesita hashes LLM adicionales. La cronología de especificación sigue en el historial de la raíz, sin cambios. No quedaron dudas bloqueantes para la actualización del pipeline.
