# Informe: recuperación de pods reemplazados

## Cambios

- `scripts/recuperar_logs_propios_v2.py`: la recuperación descubre primero todos los nombres de pod con líneas en Loki en la ventana exacta del manifiesto. `historical_selector` asigna esos nombres a cada candidato mediante coincidencia completa de `<servicio escapado>-[a-z0-9]+-[a-z0-9]{5}` y construye una alternancia de nombres exactos con escape RE2. Conserva `container="server"`; `service` sigue siendo identidad de salida, no una etiqueta consultada.
- El snapshot solo proporciona una vista previa offline para `plan_case`/`--dry-run`. Al recuperar, se reemplazan esos selectores por los derivados de Loki, incluidos pods de ReplicaSets ausentes del snapshot. Un candidato sin líneas usa un matcher de pod vacío, sin ampliar la consulta a otros servicios.
- Se mantienen las firmas de `plan_case` y `recover_case`, los defaults CLI, el rechazo de destino existente, la copia sin modificar el origen, los archivos actualizados y la estructura de `logs_recuperados`, que registra los selectores realmente utilizados.
- `tests/test_recuperar_logs_propios_v2.py`: HTTP simulado con filtrado por selector y paginación; fixtures sintéticos y cobertura del reemplazo, validación independiente, límites temporales, deduplicación y pertenencia exacta. El test de truncamiento ahora exige fallo cuando el tope deja líneas sin recuperar, según el nuevo requisito de validación.

## Descubrimiento elegido

Se pagina `query_range` con `{namespace=<namespace del caso>, container="server"}`, sin filtro por pod ni servicio, desde `times.start` hasta `times.end` inclusive, usando la misma conversión a nanosegundos y `end + 1` del colector existente. Se extraen localmente las etiquetas `pod` y después se asignan a candidatos.

La lectura amplia no aplica el tope de líneas por servicio: de hacerlo, el descubrimiento podría perder precisamente los pods que debe encontrar. Mantiene el tamaño de página configurado, solapa las fronteras y falla ante una página llena sin avance. Este mecanismo usa líneas efectivamente presentes dentro de la ventana y no presupone estabilidad del hash de ReplicaSet, fecha de creación ni una lista de casos especiales.

## Validación independiente

Al final de `recover_case`, antes de emitir el resumen de éxito, `validate_log_counts` hace una **segunda consulta amplia completa** a Loki. Asigna cada pod a los candidatos mediante su propia coincidencia anclada y cuenta PRE/POST directamente desde timestamps crudos. No llama a `historical_selector`, no reutiliza los pods descubiertos, no consulta los selectores finales y no toma los conteos esperados de los stats de recuperación.

El lado observado se obtiene releyendo el `logs.jsonl` realmente escrito. Se compara cada candidato y fase, incluidos los ceros. Solo se comparten el transporte/paginación amplia y la consulta namespace/contenedor; la construcción del selector por servicio y la asignación de validación son caminos separados.

La deduplicación independiente usa `(timestamp, todas las etiquetas ordenadas, línea original)`, igual que el exportador antes de sanear o recortar texto. Así, las repeticiones exactas de frontera no producen discrepancias falsas y streams con distintos niveles siguen siendo distintos. Toda diferencia restante levanta `ValueError`, también si procede de un tope de líneas. Un fallo conserva la copia para revisión y no emite éxito; otro intento rechaza ese destino, conforme al comportamiento previo.

## Pruebas y resultados

El fixture sintético principal tiene una ventana de 300 segundos PRE y 300 POST, un pod antiguo ausente del snapshot con **2307 líneas info + 1 unknown en PRE**, y el pod del snapshot creado exactamente en la inyección, con **6 líneas POST**. Se recuperan ambos. Se añaden un servicio con prefijo compartido y duplicados exactos/no exactos para verificar asignación y deduplicación.

Otro test sustituye deliberadamente el constructor por uno que omite el pod antiguo: la auditoría independiente falla con `export=0, Loki=2308` en PRE. También se comprueban inclusión de start/end, frontera de inyección, exclusión de líneas externas, escape RE2, silencio legítimo, dry-run sin HTTP/escrituras, hashes y origen inmutable.

Se ejecutó `python -m unittest discover -v` en ambos directorios. Se configuraron `TMP`, `TEMP` y `TMPDIR` al directorio de cada suite para mantener sus temporales dentro del alcance autorizado, y `PYTHONDONTWRITEBYTECODE=1`.

Salida final en `ejecutor_campana/`:

```text
Ran 276 tests in 215.565s

OK
```

Incluye los 9 tests del archivo de recuperación. Una primera ejecución de la suite completa alcanzó el límite del terminal de 120 segundos; se repitió con límite de 600 segundos y terminó correctamente.

Salida en `exportador/`:

```text
Ran 84 tests in 2.125s

OK
```

No fue necesario modificar código ni tests de `exportador/`.

## Confirmación de alcance

Los cambios de código, tests y este informe están en `ejecutor_campana/`; los temporales de las suites se dirigieron a los dos directorios autorizados. No ejecuté el punto de entrada del script de recuperación, no ejecuté el script contra Loki real ni contra el clúster y no accedí ni ejecuté nada contra `C:\rca_runs\`. La recuperación y su auditoría se ejercitaron únicamente con HTTP simulado y datos sintéticos.
