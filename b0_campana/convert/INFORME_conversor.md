# Informe de cierre — conversor 1.0.0

## Resultado ejecutado

Se implementó el paquete y se ejecutó el comando oficial desde `convert/` con
el intérprete indicado:

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v

Ran 21 tests in 13.065s
OK
```

Resultado real: **21 pruebas aprobadas, 0 fallos, 0 errores**. Los casos fueron
construidos en código; los temporales estuvieron bajo `convert/tests/` y fueron
eliminados por `TemporaryDirectory`. No se ejecutó el conversor sobre datos reales.

## Matriz de cumplimiento

| Requisito | Estado | Evidencia implementada y ejecutada |
|---|---|---|
| A1: cinco artefactos create-only | HECHO | Pruebas de cinco destinos, colisiones independientes y CLI con código 2; verificación de bytes y mtimes sin cambios en sobrescritura. |
| A2: métricas anchas | HECHO | Suma 2+3 y 200+300 de pods superpuestos; ausencia de muestras como null; orden, tipos, `end` excluido, no finitos, ventanas 120/240 y rechazo de `_`. |
| A3: logs | HECHO | Identidad por `service`, precisión int64 ns, orden estable, tres motivos de descarte, patrón privado en mensaje y servicio, ausencia de contenido descartado, sin pandas; frontera real 1.000.000/1.000.001. |
| A4: manifest mínimo | HECHO | Comparación completa del objeto exacto, intervalos asimétricos y serialización canónica. |
| A5: permiso | HECHO | Claves exactas en ambos propósitos, scope obligatorio/prohibido/pertenencia, valores de límites y SHA-256 contra archivos finales. |
| A6: auditoría y determinismo | HECHO | Conteos, nulls, ventanas, paso, hashes de entradas y otras cuatro salidas, rutas relativas; comparación byte a byte de los cinco archivos en ambos propósitos. Véanse las precisiones posteriores. |
| A7: entradas e importaciones | HECHO | Inspección AST de todos los módulos del paquete: importaciones permitidas, ausencia de importaciones prohibidas, único acceso por `case_dir` a los dos nombres literales; seguimiento adicional de lecturas durante conversión sintética. |
| Pruebas unittest | HECHO | Comando oficial ejecutado: 21 pruebas aprobadas. |
| Cierre: versión | HECHO | `__version__ = "1.0.0"`, comprobada por prueba. |
| Cierre: CHANGELOG | HECHO | `convert/CHANGELOG.md` creado. |
| Cierre: README | HECHO | Procedimiento, contratos, límites, precisiones y alcance en `convert/README.md`. |
| Cierre: informe en disco | HECHO | Este archivo: `convert/INFORME_conversor.md`. |

## Pruebas ejecutadas

Todas pertenecen a `tests.test_conversion.ConversionTests`:

1. `test_a7_source_inspection_and_input_read_allowlist`
2. `test_any_existing_case_destination_prevents_all_writes`
3. `test_audit_hashes_relative_paths_and_canonical_json`
4. `test_byte_determinism_all_five_outputs_both_purposes`
5. `test_case_id_authorization_and_existing_root`
6. `test_cli_module_success_overwrite_exit_2_and_no_changes`
7. `test_empty_logs_and_missing_signal_have_typed_nulls`
8. `test_end_excluded_and_audit_counts`
9. `test_exact_arrow_types_and_no_pandas_metadata`
10. `test_inconsistent_start_end_and_fractional_window_rejected`
11. `test_invalid_json_logs_error_does_not_echo_content`
12. `test_log_timestamp_validation`
13. `test_manifest_exact_asymmetric_and_canonical`
14. `test_permit_campaign_exact_keys_and_hashes`
15. `test_permit_development_exact_keys_and_hashes`
16. `test_private_and_invalid_logs_discarded_without_content`
17. `test_row_limit_failure_publishes_nothing`
18. `test_row_limit_real_million_boundary`
19. `test_scope_required_prohibited_and_membership`
20. `test_service_underscore_rejected`
21. `test_sum_overlap_null_and_order`

## Archivos creados — rutas exactas relativas al proyecto

* `convert/case_to_b0/__init__.py`
* `convert/case_to_b0/convert.py`
* `convert/case_to_b0/cli.py`
* `convert/case_to_b0/__main__.py`
* `convert/tests/__init__.py`
* `convert/tests/test_conversion.py`
* `convert/README.md`
* `convert/CHANGELOG.md`
* `convert/INFORME_conversor.md`

## Precisiones, decisiones y aspectos no verificados

* **ROOT y determinismo:** la prueba repite en la misma ruta ROOT, con idénticos
  argumentos y dependencias, retirando salidas exclusivamente sintéticas entre
  ejecuciones. Distintos ROOT deben producir permisos diferentes porque A5 exige
  una ruta absoluta en `approved_root`; también cambia su hash en auditoría.
  No se afirma identidad entre distintas versiones de PyArrow.
* **Hash de auditoría:** los hashes de salida registrados son los del manifest,
  ambos Parquet y el permiso. La auditoría no contiene su propio hash, porque
  eso introduciría una dependencia circular. El determinismo de la auditoría sí
  se verifica comparando sus bytes completos.
* **Marcas descartadas:** se informan tanto marcas distintas fuera de rango
  como muestras por pod/señal. El contador de no finitos considera las muestras
  dentro de rango y las sumas desbordadas; las muestras fuera de rango ya se
  descartan antes de evaluar sus valores. Se suman las contribuciones finitas;
  una celda sin contribuciones finitas queda null.
* **Paso detectado:** mediana de diferencias de marcas distintas de las dos
  señales mapeadas antes de filtrar ventanas. No se fuerza artificialmente 15 s;
  con datos sintéticos dispersos la mediana comprobada es 67,5 s.
* **Logs:** no se filtran por ventana, al no exigirse ese filtro en A3. Los
  descartes son excluyentes y priorizan servicio, timestamp y patrón privado.
  JSON inválido o mensaje no string aborta con diagnóstico genérico, sin contenido.
* **Límites del permiso:** los seis valores son exactamente los solicitados.
  El conversor comprueba bytes de entrada por fuente y filas por fuente; los
  límites de recursos restantes son declaraciones para el piloto. No se ha
  ejecutado ni verificado un supervisor de tiempo o memoria del piloto.
* **Publicación:** la creación es exclusiva y hay limpieza ante excepciones
  capturables. No se ha probado recuperación tras corte de energía, terminación
  forzada o carreras entre procesos. No se afirma atomicidad transaccional de
  los cinco archivos frente a esos eventos.
* **Alcance de la verificación:** no se han leído datos reales, no se ha ejecutado
  B0 ni se ha probado una integración con un clúster. No hubo acceso a red,
  instalaciones de paquetes ni lectura de `.env` o de directorios restringidos.
