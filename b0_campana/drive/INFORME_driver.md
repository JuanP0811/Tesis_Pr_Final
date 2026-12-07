# Informe de implementación y verificación — b0_drive 1.0.0

## Resultado ejecutado

Se implementó el paquete exclusivamente en `drive/`. Se leyeron fuentes y
pruebas de `core/`, `convert/`, `combine/` y `rca_k8s/` para sus contratos;
el congelado leyó únicamente la allowlist de fuentes/recursos solicitada,
incluido `REGLAS_EVALUACION_B0.md`. No se modificaron paquetes hermanos.
No se utilizaron red, clúster, datos reales, archivos de verdad ni `.env`.

Última ejecución, desde `b0_campana/drive/`:

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v

Ran 10 tests in 35.041s
OK
```

Resultado real: **10 pruebas ejecutadas, 0 fallos, 0 errores**. Los mensajes
JSON `ERROR` de las pruebas negativas son resultados esperados y comprobados.
Todos los temporales se crearon bajo `drive/tests/_tmp/`, usando
`tempfile.mkdtemp(dir=...)`; se eliminaron al terminar cada prueba.

## Matriz de cumplimiento

| Elemento | Estado | Evidencia / alcance realmente verificado |
|---|---|---|
| A1: inventario y congelado canónico | HECHO | Dos invocaciones CLI en procesos distintos produjeron bytes idénticos; se comprobó la serialización canónica y presencia de perfiles/lock. |
| A1: create-only y verificación | HECHO | Segundo create rechazado; verify OK y MISMATCH ejecutados; copia temporal detectó `.py` cambiado, añadido y faltante con las tres claves exactas. |
| A2: desarrollo extremo a extremo | HECHO | CLI real: conversión, piloto con controles activos, K8s y combinación; variantes `b0_core`/`b0_k8s`, permiso de desarrollo e informe interno verificados. |
| A2: campaña y preflight | HECHO | Caso sintético `case-2001`, ventana 300/300, con seam privado Python; salida de propósito campaña sin `development_integration` en ningún JSON del piloto. CLI rechaza conjunto incompleto; falta/mismatch del congelado devuelve 2 y deja trabajo vacío. |
| A2: fallos y continuación | HECHO | Métricas corruptas fallan en convert y el siguiente caso completa. Estado K8s corrupto falla tras completar piloto y conserva sus artefactos. No hay reintentos. |
| A2: reanudación | HECHO | Predicción completada omitida e intacta; parcial marcado `needs_manual_cleanup`; fallo previo de conversión sin artefactos tampoco se reintenta. |
| A2: resumen y agregado | HECHO | Dos ejecuciones independientes produjeron el mismo resumen byte a byte; ausencia de rutas/relojes; agregado real informa el caso faltante. |
| A2: stderr seguro | PARCIAL | Se conservan las posiciones y hashes de hasta las últimas 20 líneas, no las líneas literales. La redacción protege datos/rutas, pero pierde la legibilidad del diagnóstico original. |
| A2: timeout por paso | PARCIAL | Configurado e inspeccionado `timeout=1800`; no se provocó un timeout real de 1800 s. |
| A3: inspección de fuentes | HECHO | Pruebas AST de imports prohibidos, ausencia de ejecución con shell, opciones de controles y sitios de escritura explícitos; runner no contiene nombres de archivos de entrada del caso. |
| Pruebas sintéticas reales | HECHO | Suite oficial completa, 10/10; sin dobles en los pipelines. Ventanas 120/240 y 300/300, paso 15 s, tres servicios, métricas, logs y eventos. |
| Cierre: versión y changelog | HECHO | `__version__ = "1.0.0"` comprobado; CHANGELOG creado. |
| Cierre: README e informe | HECHO | Ambos archivos escritos con procedimientos, resultados y límites. |
| Ejecución de los 29 casos de campaña | NO HECHO | Se implementó la restricción de conjunto; solo se ejecutó el caso de campaña sintético mediante el seam privado exigido. No se ejecutó sobre datos reales. |
| Congelado definitivo de una campaña aprobada | NO HECHO | Solo se crearon congelados temporales de prueba; el procedimiento para generar y conservar el definitivo queda en README. |

## Pruebas incluidas y ejecutadas

1. `test_campaign_freeze_preflight_no_writes`
2. `test_corrupt_metrics_continues_and_summary_deterministic`
3. `test_failed_step_continues_no_retry_and_preserves_partial`
4. `test_freeze_copy_changed_added_missing`
5. `test_freeze_create_only_deterministic_cli`
6. `test_nonempty_and_foreign_resume_rejected_without_changes`
7. `test_real_campaign_private_seam_and_public_rejection`
8. `test_real_dev_e2e_and_resume`
9. `test_stderr_redaction_and_source_prohibitions`
10. `test_write_sites_are_explicit_and_confined`

La primera ejecución tuvo 8 pruebas y 1 fallo de aserción sobre el nombre del
propósito de desarrollo del envoltorio del piloto. Tras ajustar esa aserción al
contrato real y ampliar la suite, hubo una ejecución de 10/10 en 33.797 s.
Después de fortalecer la reanudación sin reintentos y el registro inicial del
run, se ejecutó nuevamente la suite completa: **10/10 en 35.041 s**.

## Archivos creados (rutas relativas exactas)

- `drive/b0_drive/__init__.py`
- `drive/b0_drive/runner.py`
- `drive/b0_drive/freeze.py`
- `drive/b0_drive/cli.py`
- `drive/b0_drive/__main__.py`
- `drive/tests/__init__.py`
- `drive/tests/test_drive.py`
- `drive/README.md`
- `drive/CHANGELOG.md`
- `drive/INFORME_driver.md`

Directorio auxiliar creado por las pruebas: `drive/tests/_tmp/`.
Las entradas, salidas y copias temporales anidadas se eliminan mediante cleanup.

## Observaciones de paquetes hermanos

### `core/`

Se observó una diferencia relevante de nomenclatura, no corregida:
`core/src/rca_b0/v2/pilot_engine.py`, función `envelope`, fija el propósito
externo de desarrollo como
`development_integration_not_reserved_evaluation`. El permiso de conversión y
`run_report_v2.json.frozen_contract_view.purpose` conservan exactamente
`development_integration`. La prueba inicial suponía la misma etiqueta en el
envoltorio y por eso falló; la aserción final verifica ambos niveles.

En campaña, el piloto real sustituye ese propósito y la comprobación de ausencia
de la cadena `development_integration` pasó para todos sus JSON publicados.
No se observó un fallo técnico de `core/` en los casos sintéticos válidos.

### `convert/`, `rca_k8s/`, `combine/`

No se observaron fallos de implementación en los pipelines sintéticos válidos.
El rechazo de métricas JSON corruptas por convert y de estado JSON corrupto por
K8s fue intencional y esperado, no evidencia de un defecto de esos paquetes.
El combinador y su agregado completaron con paquetes reales.

`combine` publica el agregado create-only. Por ello la reanudación conserva un
agregado ya existente; no intenta sobrescribirlo. Esta decisión es válida para
la reanudación conservadora implementada, pero un cambio manual posterior de
predicciones puede dejar ese agregado desactualizado.

## Decisiones y límites explícitos

- Los fallos se expresan con estado principal `failed` y `failed_step`;
  si hay parciales se añade `needs_manual_cleanup: true`. En reanudación, el
  estado principal pasa a `needs_manual_cleanup`. Esta interpretación conserva
  las dos indicaciones del enunciado sin perder el hecho del fallo.
- La reanudación también bloquea intentos previos registrados aunque no
  dejaran archivos. No se realizan reintentos automáticos de esos fallos.
- Si el proceso se interrumpe dentro del primer paso, el log inicial ya existe;
  los artefactos parciales conocidos permiten bloquear su reejecución. No se
  inyectaron interrupciones abruptas del sistema durante la suite.
- `stderr_tail` no guarda texto arbitrario: hashes por línea impiden conservar
  rutas, fragmentos de datos o trazas. Es la principal interpretación parcial
  respecto a guardar las líneas originales; queda documentada en README.
- Un congelado sobre copia usa los hashes de archivos de esa copia; los perfiles
  se obtienen siempre importando las funciones reales de los paquetes del
  proyecto. La prueba modifica únicamente archivos del driver en la copia.
- La inspección de fuentes cubre los sitios de escritura de este paquete;
  los destinos de cada subproceso se fijan bajo work-root. No es una prueba
  exhaustiva de todas las rutas de error internas de los paquetes hermanos.
- Predicciones existentes al reanudar se omiten por existencia, conforme al
  contrato; no se valida su integridad ni su exactitud científica.
- El timeout y el fallo al iniciar proceso están implementados con códigos
  124/127, pero no se provocaron en ejecución. Tampoco se ensayaron disco lleno,
  concurrencia de dos drivers, cancelación externa ni ataques con enlaces.
- La versión de una distribución relevante ausente se representa como `null`;
  si falta una dependencia necesaria, el subproceso real fallará técnicamente.
- La suite verifica funcionamiento y contratos del flujo; no mide eficacia RCA
  ni realiza evaluación contra verdad de referencia.
