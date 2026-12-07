# Informe de implementación y verificación — diagnóstico B0 1.0.0

## Resultado observado

Se implementó el paquete y se ejecutó el comando oficial **desde `diagnose/`**:

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v

Ran 49 tests in 0.933s

OK
```

Resultado final real: **49 pruebas ejecutadas, 0 fallos, 0 errores**. No se ha
ejecutado ningún diagnóstico con datos reales. Todos los fixtures se generaron
en código, con directorios temporales bajo `diagnose/tests/_tmp/`.

## Matriz de cumplimiento

| Elemento | Estado | Implementación y evidencia ejecutada |
|---|---|---|
| A1. Perfil congelado | HECHO | `rules.py`: único `RULES_PROFILE`, nombres, precedencia, motivos, señales, citas, campos permitidos, plantillas y salvedades. `test_profile_and_version` verifica versión y hash contra JSON canónico. |
| A2. Evidencia de tipo | HECHO | OOM K2, crash loop K1/K2/K3, memoria y CPU por entidad elegible y referencia al hallazgo disparado. Pruebas de cada disparador, todas las citas, precedencias, secundarios, K4/K5 sin tipo, entidad duplicada y señal no mapeada. |
| A3. Hallazgos | HECHO | Campos estructurados; conversión de racionales; orden estable; K disparadas y resumen en `findings.k8s_not_triggered`. Pruebas de unión por id, rechazo del uso de `derived_refs`, números esperados, solo disparados y ausencia de mensajes. |
| A4. Decisión | HECHO | Solo variante `b0_k8s`, cuatro situaciones, alternativas, no rankeados, metadatos y frases fijas. Pruebas de empate sin elección con `z-source` antes de `a-symptom`, sin bandas, servicio desconocido y presencia en cualquiera de las dos fuentes. |
| A5. CLI | HECHO | `diagnose`, `batch` y entrada `-m`; escritura exclusiva y JSON canónico. Pruebas de segunda escritura con salida 2, padre ausente, dos archivos idénticos, batch sintético de tres casos y congelado no coincidente sin salida creada. |
| A6. Scoring puro | HECHO | Docstring de regla solicitada, normalización de los cuatro tipos y error por desconocido. Pruebas con booleanos esperados a mano para acierto, servicio incorrecto, tipo incorrecto, solo localización, empate y ausencia de candidatos. No realiza E/S. |
| A7. Congelado | HECHO | SHA-256 de siete fuentes `.py`, perfil, archivo de localización y dos resúmenes opcionales; nombres relativos. Se ejecutaron create/verify, repetición create-only, cambios de fuente sobre copia temporal, localización sintética, agregado del run y nombre relativo. |
| A8. Restricciones | HECHO | Inspección AST de imports estándar y sitios de E/S; prueba instrumental de las cuatro lecturas exactas del diagnóstico; pruebas de exclusión de mensajes y fragmentos prohibidos, incluidos agregado y congelado. Sin red, clúster ni procesos externos desde el paquete. Las fuentes `.py` se leen únicamente para A7. |
| Pruebas oficiales | HECHO | Comando oficial ejecutado: 49 pruebas, OK. Las llamadas CLI se verifican dentro del proceso mediante `main`, y la entrada del módulo mediante `runpy`; no se importa `subprocess`. |
| Cierre 1: versión | HECHO | `diagnose/b0_diagnose/__init__.py`: `__version__ = "1.0.0"`, comprobada por prueba. |
| Cierre 2: historial | HECHO | `diagnose/CHANGELOG.md` creado, con entrada 1.0.0. |
| Cierre 3: documentación | HECHO | `diagnose/README.md` creado con procedimiento, tabla de reglas, límites, esquema de salidas, congelado y scoring. |
| Cierre 4: recuento real | HECHO | 49 pruebas; resultado literal registrado al inicio de este informe. |
| Cierre 5: informe en disco | HECHO | Este archivo: `diagnose/INFORME_diagnostico.md`. |

## Cobertura ejecutada

### Decisión y evidencia: 27 pruebas

`tests.test_diagnosis.DiagnosisTests` cubre:

- OOM por K2, OOM con memoria y OOM con reinicios.
- Crash loop por K3, K1 solo y K2 con `Error`, además de citas K1/K2/K3 juntas.
- Memoria, CPU y ambos tipos con precedencia y secundarios.
- K4 sola con score 3 y K5 sola sin afirmar tipo; resumen de K no disparadas.
- Empate sin elegir, ausencia de bandas, alternativas y no rankeados.
- Unión de métricas por id, orden, racionales, `mad_ratio` nulo y solo disparados.
- Señal no mapeada; referencias derivadas que no deben unir.
- Servicio superior desconocido y servicio presente en solo una de las fuentes.
- Entidades duplicadas de métricas/logs e ineligibilidad.
- Determinismo byte a byte, no modificación de los argumentos y perfil canónico.
- Exclusión de mensajes de eventos, explicaciones libres y fragmentos prohibidos.

### Scoring: 5 pruebas

`tests.test_diagnosis.ScoringTests` cubre normalización y error, aciertos completos
y parciales, localización sin tipo, candidatos de empate y abstención vacía.

### Archivos, CLI y congelado: 15 pruebas

`tests.test_cli_freeze.FilesystemTests` cubre creación exclusiva, padres ausentes,
entrada del módulo, batch de tres casos, determinismo de agregados, congelado
válido/no coincidente, obligación del argumento de localización, cambios de
fuentes sobre copia, cambios de entradas registradas, manifiestos inválidos,
rechazo de JSON no finito y protección de agregado/congelado contra contenido
prohibido.

### Inspección de fuentes: 2 pruebas

`tests.test_cli_freeze.SourceInspectionTests` inspecciona imports y enumera los
sitios de lectura/escritura; también instrumenta las lecturas del diagnóstico
para cotejarlas con sus cuatro entradas exactas.

Total: **27 + 5 + 15 + 2 = 49**.

## Archivos creados — rutas exactas relativas a la raíz del proyecto

1. `diagnose/b0_diagnose/__init__.py`
2. `diagnose/b0_diagnose/rules.py`
3. `diagnose/b0_diagnose/diagnose.py`
4. `diagnose/b0_diagnose/scoring.py`
5. `diagnose/b0_diagnose/freeze.py`
6. `diagnose/b0_diagnose/cli.py`
7. `diagnose/b0_diagnose/__main__.py`
8. `diagnose/tests/__init__.py`
9. `diagnose/tests/fixtures.py`
10. `diagnose/tests/test_diagnosis.py`
11. `diagnose/tests/test_cli_freeze.py`
12. `diagnose/tests/_tmp/.gitkeep`
13. `diagnose/README.md`
14. `diagnose/CHANGELOG.md`
15. `diagnose/INFORME_diagnostico.md`

Los fixtures y las copias temporales de código generados por las pruebas se
eliminaron con la limpieza de cada prueba. No se generó un congelado de la
localización real ni se modificó el paquete activo para probar mutaciones.

## Interpretaciones, puntos dudosos y límites

1. **Ubicación del resumen K8s:** el requisito pide un resumen aparte sin fijar
   su nivel exacto. Se eligió `findings.k8s_not_triggered` para que cada causa o
   candidato conserve juntos sus hallazgos positivos y negativos.
2. **Copia de evidencia frente a exclusión de texto libre:** para el esquema
   especificado se conservan valores y orden de listas. Campos extra ajenos a
   ese esquema se excluyen por lista permitida, especialmente `message`. Es
   una proyección del contrato, no una copia indiscriminada de extensiones.
3. **Orden de métricas multiseñal:** una señal por observación sigue exactamente
   `(signal, finding_id)`. Si un hallazgo se enlaza a varias señales, se usa la
   tupla de todas las señales ordenadas como primera clave y se emite un solo
   registro. No se inventa una señal primaria.
4. **K3:** la regla usa cualquier K3 en estado disparado, tal como exige A2.
   El motivo `CrashLoopBackOff` está en el perfil, pero no se introduce un
   filtro adicional que contradiga esa condición.
5. **Rutas del congelado:** se registran relativas a su archivo. En `verify`
   pueden darse explícitamente o resolverse desde lo registrado; en `batch`
   con congelado la localización debe darse explícitamente y el run se toma
   de `--run-dir`. Si no se fijó run al crear el congelado, no se verifican sus
   resúmenes. Esta opción está documentada; para fijarlos hay que crear con run.
6. **Lecturas de fuentes:** A7 exige leer `.py` para calcular sus hashes. Se
   interpreta como la excepción necesaria a la enumeración de JSON de A8;
   no se inspeccionan módulos de otros subsistemas.
7. **Garantía sintética:** se verificaron los esquemas suministrados mediante
   fixtures; no se comprobó compatibilidad con salidas reales ni se midió
   calidad diagnóstica real. No se leyó ningún archivo de evaluación, `.env`
   ni el `FREEZE.json` real.
8. **Alcance causal:** no hay desempate causal entre servicios, ni trazas, ni
   validación de la causalidad física. La evidencia determina etiquetas por
   reglas y puede describir un síntoma. Un empate siempre se abstiene.
9. **Alcance del congelado:** no incluye documentos, tests o intérprete. Los
   cuatro archivos por caso se identifican mediante sus hashes de entrada,
   pero el manifiesto opcional del run solo fija sus dos resúmenes.
10. **Estados y fallos:** el batch finalizado devuelve 0 aun con casos fallidos;
    estos se conservan en `failed_cases`. Los fallos globales devuelven 2. No
    existe reintento ni borrado para intentar recuperar una salida parcial.
11. **Protección de contenido:** cualquier serialización cuyos valores dinámicos
    contienen los fragmentos prohibidos se rechaza con `INPUT_INCONSISTENT`.
    Esto puede rechazar identificadores o nombres relativos que los incluyan
    aunque no sean texto narrativo. El batch verifica preventivamente sus
    identificadores antes de crear salidas; no transforma ni renombra casos.
    Este punto se reforzó tras la primera ejecución (48 pruebas correctas), y
    motivó una prueba adicional y la segunda ejecución oficial (49 correctas).

## Acciones realizadas dentro del alcance

Las escrituras de implementación y documentación se limitaron a `diagnose/`.
Se consultó el listado de la raíz para verificar la ubicación y el intérprete,
sin abrir archivos de los subsistemas excluidos. Las dos ejecuciones de shell
fueron el comando oficial de unittest con el intérprete indicado. No se usó
red, clúster ni datos reales.
