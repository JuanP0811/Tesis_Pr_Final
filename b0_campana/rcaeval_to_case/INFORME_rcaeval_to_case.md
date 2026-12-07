# Informe de implementación

## Alcance y aislamiento

El paquete se implementó íntegramente en `b0_campana/rcaeval_to_case/`, tomando
como especificación `TAREA_rcaeval_to_case.md`. No utiliza código ni esquemas de
los paquetes de producción. Las constantes se transcribieron literalmente.
Las únicas dependencias son la biblioteca estándar y `pyarrow`.

Los parquets de las pruebas se generan en código y se escriben en directorios
temporales dentro de este paquete. No se usan archivos reales de
`rca_blind_runs/`, red, clúster, instalaciones ni `subprocess`.

## Diseño

- `builder.py` implementa la transformación y concentra las constantes.
- `__init__.py` expone `build_case`.
- `cli.py` procesa el subcomando `build`; `__main__.py` permite `python -m`.
- Las métricas conservan el orden original de las filas y sus tiempos enteros.
  Los diez servicios aparecen siempre, con una serie CPU y una de memoria.
  Los valores NaN y null se convierten a null. No se derivan señales adicionales.
- Los logs conservan todas las filas y los nombres originales. La conversión
  a nanosegundos usa enteros, evitando pérdida de precisión por float.
- Las trazas construyen una sola vez el índice `(traceID, spanID)`. Se normaliza
  el servicio tanto del hijo como del padre antes de decidir si hay arista.
  Se contabiliza cada span elegible, no una llamada por traza.
- El conteo de trazas únicas y los conteos de spans propios consideran todo el
  parquet, incluidos spans fuera de ventana o descartados como aristas.
- Los percentiles ordenan duraciones por arista/fase y usan la posición
  `(n - 1) * q`, interpolación lineal y `round(valor, 3)`. No se usa NumPy.
- Los JSON se escriben en UTF-8, con saltos de línea explícitos, orden estable
  de construcción y `allow_nan=False`. Los logs son JSONL sin indentación.
- Se crea `OUT` con `mkdir` exclusivo antes de leer las entradas. Si falla la
  creación, nunca se ejecuta la limpieza. Si falla cualquier operación posterior,
  se elimina la carpeta creada, también ante interrupciones de Python.

## Ambigüedades resueltas explícitamente

1. **Extremo final de POST:** la cadena `phase_convention` especificada indica
   `POST=[t_inject, end]`, pero el algoritmo exige `t_s < analysis.end`. Se
   conserva literalmente la cadena y se aplica el algoritmo: el instante exacto
   `analysis.end` no entra en ninguna arista. Se prueban ambos extremos y los
   microsegundos inmediatamente anteriores.
2. **Precisión temporal de trazas:** en lugar de dividir `startTime` y comparar
   floats, se multiplican los límites enteros por un millón y se comparan los
   microsegundos enteros. Es la misma ventana matemática sin redondeo flotante.
3. **Estado global con trazas vacías:** se conservan `available=true`,
   `partial=false`, `reliable=true`, tal como exige el formato. Los emisores
   quedan individualmente en `no_data`; los no emisores, en `unavailable`.
4. **No emisor con spans sintéticos:** el estado `unavailable` tiene precedencia
   incluso si aparece un span suyo. El diccionario de conteos solo incluye los
   servicios de `TRACE_EMITTERS`, según la especificación.
5. **Filtro de extremos:** se usa exactamente la expresión del algoritmo. Una
   raíz hacia un servicio desconocido se conserva si no está excluido. Una
   arista entre dos desconocidos se elimina. Un extremo en `ALWAYS_EXCLUDED`
   elimina la arista incluso cuando el otro es candidato.
6. **Directorios padre:** el padre de `OUT` debe existir; no se crean ancestros
   que quedarían fuera del rollback. Las entradas no se modifican.
7. **Manifiestos inválidos:** se requieren segundos enteros (no booleanos) y
   `reference.start <= reference.end == analysis.start <= analysis.end`.
   Se admiten ventanas de longitud cero; cualquier incumplimiento provoca error
   y rollback. El identificador debe ser un prefijo de archivo sin separadores.
8. **Infinito y datos fuera del contrato:** solo NaN/null reciben conversión a
   null. Un infinito no se serializa como JSON no estándar: causa error y
   rollback. No se inventan números ni reparaciones de datos.
9. **IDs de span repetidos dentro de una traza:** la entrada válida presupone
   unicidad de `(traceID, spanID)`. Si se repite, el índice conserva la última
   fila del parquet; cada fila sigue siendo evaluada como llamada. No se hace
   deduplicación implícita.
10. **Ejecución de pruebas desde el paquete:** el archivo de pruebas incorpora
    el padre del paquete a `sys.path` para que funcione el comando de discovery
    solicitado sin instalación. No lee código de los paquetes vecinos.

## Verificación

Las pruebas verifican los seis archivos y los objetos completos de métricas,
trazas y señales ausentes contra expectativas literales, además de las rutas
de error. Incluyen padre en otra traza, padres posteriores al hijo, raíces,
anidamiento, exclusiones, fases vacías, percentiles, unidades, telemetría
ausente, conservación de logs, datos vacíos, estados por servicio, create-only,
parquet corrupto después de escribir cuatro salidas, fallo de escritura final,
manifiestos inválidos, CLI y determinismo byte a byte.

Comando prescrito, desde `rcaeval_to_case/`:

```console
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Resultado final: **25 pruebas ejecutadas en 1.128 s; todas correctas (`OK`)**.
El comando se ejecutó dos veces. La primera ejecución detectó una expectativa
UTC escrita incorrectamente en el fixture de prueba (22:44 en lugar de 21:24
para el epoch 1705353840); se corrigió esa expectativa. La segunda ejecución
completa pasó sin errores. La salida completa final se reporta al finalizar
la tarea.
