# case_to_b0 1.0.0

Conversor local de una carpeta del exportador a las entradas y al permiso del
piloto B0. Dependencias: biblioteca estándar, `pyarrow` y únicamente
`rca_b0.contracts.PRIVATE_TEXT` del paquete instalado `rca_b0`.

## Procedimiento exacto

Ejecutar desde `b0_campana/convert/`, usando el entorno existente. No instalar
paquetes. `ROOT` debe ser un directorio ya creado. Sustituir `DIR` y `ROOT` por
las rutas autorizadas del caso y de la salida, respectivamente:

```sh
../.venv/Scripts/python.exe -B -m case_to_b0 convert --case-dir DIR --out-root ROOT --purpose campaign_evaluation --campaign-scope case-2001,case-2002 --authorization-basis "Autorización para esta campaña"
```

Para integración de desarrollo:

```sh
../.venv/Scripts/python.exe -B -m case_to_b0 convert --case-dir DIR --out-root ROOT --purpose development_integration --authorization-basis "Autorización para integración"
```

En campaña, el identificador del caso debe aparecer en `--campaign-scope`.
La lista se valida, elimina duplicados y ordena alfabéticamente. En desarrollo,
la opción está prohibida, incluso si está vacía. El fundamento de autorización
debe contener texto no blanco y se conserva literalmente.

Salida exitosa: código 0 y ruta relativa del manifest por stdout. Errores de
argumentos, entradas inválidas y colisiones: código 2; diagnóstico por stderr.
Si existe cualquiera de los tres destinos del caso (directorio de entradas,
permiso o auditoría), se rechaza la conversión antes de leer las fuentes y sin
modificar esos destinos. Los contenedores compartidos `inputs/`, `permits/` y
`audit/` pueden existir; se crean si faltan. La escritura usa creación exclusiva,
sin reutilizar el directorio del caso. Ante errores durante la publicación se
retiran los archivos creados por esa ejecución.

## Entrada

El nombre de `DIR` debe satisfacer `case-[a-z0-9]{4,32}`. Solo se abren:

* `metrics.json`: objeto con `window` y `services`. Las fechas de `window`
  terminan en `Z` y representan segundos enteros; `pre_seconds` y `post_seconds`
  son enteros positivos. Se valida tanto `start = t_inject - pre_seconds` como
  `end = t_inject + post_seconds`.
* `logs.jsonl`: un objeto JSON por línea. `ts_ns` es una cadena de entero decimal
  representable como int64; `service` es una cadena no vacía; `line` es una
  cadena. `ts`, `phase`, `pod` y `container` no determinan la identidad ni el tiempo.

No se admiten enlaces simbólicos en el directorio de caso o en las dos fuentes.
Un JSON inválido o una estructura inválida aborta con diagnóstico sin contenido
de logs. No se imprimen excepciones del decodificador que puedan revelar texto.

## Salida create-only

```text
ROOT/
  inputs/<case_id>/
    <case_id>_experiment_manifest.json
    <case_id>_metrics.parquet
    <case_id>_logs.parquet
  permits/<case_id>.permit.json
  audit/<case_id>.conversion_audit.json
```

### Métricas

Tabla ancha: `time` int64 no nulo, seguido de todas las columnas `<servicio>_cpu`
y después de todas las `<servicio>_mem`, con servicios alfabéticos dentro de
cada grupo. Las columnas de señales son float64 anulables. Un servicio con `_`
se rechaza con `CONVERT_SERVICE_NAME`.

Se mapean exclusivamente `cpu_usage_cores` y `memory_working_set_bytes`. Se suman
las contribuciones finitas de todos los pods por marca y servicio. Si no hay
contribuciones válidas, la celda es null. Una suma que desborda float64 también
se convierte a null. No se rellena con cero ni se interpola.

Las filas son la unión ordenada de marcas de las dos señales mapeadas dentro
de `[S, fin)`, donde `S = t_inject - pre_seconds` y
`fin = t_inject + post_seconds`. Se excluye la marca `end` del exportador.
`restarts_total` y `container_ready` no se incorporan a la tabla.

### Logs

Columnas exactas: `timestamp` int64, `container_name` string y `message` string.
Se utiliza el entero de `ts_ns`, el campo `service` y el campo `line`, respectivamente.
Orden estable por tiempo, servicio y posición original. Se conserva el tiempo
original en nanosegundos sin pasar por float. No se aplica filtro temporal a logs.

Se descartan filas sin servicio válido, sin `ts_ns` válido o con coincidencia de
`PRIVATE_TEXT` en servicio o mensaje. Cada fila descartada se cuenta una sola
vez, con esa prioridad. No se guardan sus textos en ningún artefacto.
Más de 1.000.000 de filas conservadas produce `CONVERT_ROW_LIMIT`; nunca se trunca.

Ambos Parquet se construyen directamente con Arrow, sin pandas, usando Snappy,
`use_dictionary=False`, versión Parquet 2.6 y grupos de 65.536 filas. También se
rechazan más de 1.000.000 de filas de métricas.

### Manifest y permiso

Manifest RE2 mínimo versión `0.1.0`: solo `case_id`, `manifest_version`,
`sources` y `temporal_policy`. Intervalos semiabiertos de referencia `[S,T)` y
análisis `[T,fin)`, en segundos enteros. No se agregan campos de tarea o evaluación.

Permiso versión `2.0.0-i5a`, con `approved_root` absoluto resuelto, nombres de
fuentes locales y SHA-256 de los bytes finales releídos de disco. Contiene
`data_kind=historical`, unidades `metrics=s` y `logs=ns`, propósito y fundamento.
`excluded_from_reserved` es falso para campaña y verdadero para desarrollo.
Solo los permisos de campaña contienen la lista `campaign_scope`.

Los límites declarados en el permiso son:

| Límite | Valor |
|---|---:|
| max_input_bytes | 134217728 |
| max_rows_per_source | 1000000 |
| max_decoded_bytes | 536870912 |
| max_artifact_bytes | 268435456 |
| max_output_bytes | 805306368 |
| max_wall_seconds | 900 |

El conversor controla el tamaño por fuente de entrada y el número de filas;
los restantes límites se transportan como parte del contrato del piloto, sin
implementar aquí un supervisor de recursos del piloto.

### Auditoría y determinismo

JSON UTF-8 canónico: claves ordenadas, separadores compactos y salto final,
igual que los otros JSON. Incluye versión, hashes de las dos entradas, ventanas
y duraciones, servicios, mapeo, regla `sum_per_timestamp` y conteos:

* `out_of_range_timestamps_discarded`: marcas distintas fuera de rango.
* `out_of_range_samples_discarded`: muestras fuera de rango por pod y señal.
* `nonfinite_values_to_null`: contribuciones no finitas dentro del rango más
  sumas que desbordan; las muestras ya descartadas por tiempo no se contabilizan
  de nuevo aquí.
* `null_cells_by_column`: solo el total por columna de señal, sin posiciones.
* Logs leídos, escritos y descartados por los tres motivos.

El paso detectado es la mediana de diferencias positivas entre marcas distintas
de las señales mapeadas, antes del filtro temporal; null si hay menos de dos.
Los huecos pueden hacer que esta mediana difiera del paso nominal del exportador.

`output_sha256` contiene hashes del manifest, los dos Parquet y el permiso, con
rutas relativas a ROOT. La auditoría no incluye su propio hash: un autohash
introduciría una dependencia circular. No contiene relojes de ejecución,
usuarios, rutas absolutas ni mensajes.

El determinismo byte a byte de los cinco archivos se verifica para las mismas
entradas, argumentos, ruta ROOT y versiones de dependencias. Para repetir la
verificación se retiran únicamente las salidas sintéticas entre ejecuciones:
una segunda ejecución normal sobre destinos existentes debe fallar. Cambiar
ROOT cambia obligatoriamente `approved_root` en el permiso y su hash en auditoría.
No se promete identidad entre versiones diferentes de PyArrow.

## Pruebas sintéticas

Comando oficial, desde `convert/`:

```sh
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Todos los casos se construyen en código y los temporales se crean dentro de
`convert/tests/`, con limpieza automática. La frontera de logs se prueba con
1.000.000 y 1.000.001 filas reales en memoria. La CLI se ejecuta con el mismo
intérprete mediante procesos de prueba. La inspección A7 se limita al paquete
`case_to_b0/`; este no importa `subprocess`.

## Alcance

No consulta red ni clúster. No recolecta, transforma ni genera trazas o datos
K8s; no abre los otros JSON del exportador ni `.env`. No ejecuta el piloto,
no deduce causas raíz, no inventa señales y no genera fuentes `traces` o
`kubernetes`. Las pruebas no utilizan datos reales.
