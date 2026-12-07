# case_to_pilot_rcaeval 1.0.0

Conversor offline de un caso RCAEval en Parquet al transporte autorizado del piloto
B0. Valida y reempaqueta: conserva literalmente los tres Parquet, proyecta el
manifest mínimo y genera permiso y auditoría deterministas. No requiere red,
clúster, claves ni instalación de paquetes.

## Ejecución

Desde `b0_campana/convert_rcaeval/`, con biblioteca estándar, `pyarrow` y el
paquete `rca_b0` ya disponibles en el entorno del proyecto:

```bash
../.venv/Scripts/python.exe -B -m case_to_pilot_rcaeval convert --case-dir DIR --out-root ROOT --purpose development_integration --authorization-basis "Autorización explícita"
```

Para campaña:

```bash
../.venv/Scripts/python.exe -B -m case_to_pilot_rcaeval convert --case-dir DIR --out-root ROOT --purpose campaign_evaluation --campaign-scope case-0001,case-0002 --authorization-basis "Autorización explícita de campaña"
```

`ROOT` debe existir y ser directorio. `DIR` es un único caso explícito; no hay
descubrimiento de carpetas. El identificador debe satisfacer
`case-[a-z0-9]{4,32}` y ser compatible con el consumidor instalado:
`case-` seguido de 4–8 dígitos o `case-dev` seguido de 4 dígitos. Véase el
informe para la incompatibilidad entre los dos contratos.

`--authorization-basis` debe contener algún carácter distinto de espacio y se
conserva literalmente, incluidos espacios. En campaña, el alcance es obligatorio,
de 1 a 64 identificadores compatibles, ordenado lexicográficamente, sin
duplicados y con el caso de entrada incluido. No se corrige ni normaliza una
lista inválida. En desarrollo, la opción está prohibida, incluso vacía.

Éxito: código 0 y una sola línea en stdout:
`inputs/<case_id>/<case_id>_experiment_manifest.json`.
Error: código 2 y diagnóstico en stderr; no se imprimen mensajes de logs ni
excepciones crudas del lector Parquet. `--help` conserva el comportamiento
estándar de argparse y devuelve 0.

## Entrada y validación

Se abren exclusivamente los cuatro nombres literales:

- `<case_id>_experiment_manifest.json`.
- `<case_id>_metrics.parquet`.
- `<case_id>_logs.parquet`.
- `<case_id>_traces.parquet`.

Archivos adicionales no se enumeran, leen ni copian. Se rechazan enlaces
simbólicos en las entradas, sus antecesores y las rutas de salida. Se requieren
archivos regulares y un directorio de caso válido.

El manifest debe ser JSON válido sin claves duplicadas ni constantes no finitas,
de hasta 1 MiB, con identidad coincidente, versión `0.1.0`, las tres fuentes
exactas y convención `[start,end)`. Ambas ventanas tienen extremos enteros
(booleanos excluidos), duran entre 60 y 3600 segundos inclusive y son contiguas.
Sólo se publican identidad, versión, fuentes y las dos ventanas con su convención;
se descartan campos extra, también dentro de las ventanas.

Cada Parquet se limita a 134217728 bytes y 1000000 filas. Se inspeccionan footer,
metadatos y esquema con `ParquetFile`, sin decodificar tablas completas:

- Métricas: `time` int64 obligatorio; las columnas de medidas y auxiliares se
  conservan sin filtrar ni transformar.
- Logs: exactamente `timestamp` int64, `container_name` string y `message` string;
  el orden de columnas no importa para la validación y no se altera al copiar.
- Traces: Parquet abrible sin lista cerrada de columnas.

No se inspeccionan valores de observaciones ni se filtra texto privado: el
objetivo es preservar los bytes. La validación de páginas de datos y las reglas
posteriores de ingestión corresponden al consumidor. Las unidades fijas del
formato RCAEval son `metrics=s`, `logs=s`, `traces=us`, documentadas por fixtures
con segundos Unix de diez dígitos y microsegundos de dieciséis dígitos.

## Salida y create-only

```text
ROOT/
  inputs/<case_id>/
    <case_id>_experiment_manifest.json
    <case_id>_metrics.parquet
    <case_id>_logs.parquet
    <case_id>_traces.parquet
  permits/<case_id>.permit.json
  audit/<case_id>.conversion_audit.json
```

Son cinco artefactos auditados (manifest, tres Parquet, permiso) y una auditoría.
El JSON es UTF-8, claves ordenadas, sin escapes ASCII innecesarios, separadores
compactos y salto de línea final. Los hashes SHA-256 de salida se calculan
releyendo los archivos publicados, incluido el permiso. La auditoría incluye
versión, hashes de las cuatro entradas, ventanas en segundos y hashes de los
cinco artefactos con rutas POSIX relativas a ROOT. No incluye su propio hash,
relojes, rutas absolutas ni texto de observaciones o autorización.

El permiso usa `2.0.0-i5a`, `data_kind=historical`, raíz absoluta resuelta y
`excluded_from_reserved=true` sólo para desarrollo. Contiene los límites:

| Límite | Valor |
| --- | ---: |
| max_input_bytes | 134217728 |
| max_rows_per_source | 1000000 |
| max_decoded_bytes | 536870912 |
| max_artifact_bytes | 268435456 |
| max_output_bytes | 805306368 |
| max_wall_seconds | 900 |

El conversor aplica los límites de bytes por entrada y de filas; los restantes
se declaran para el transporte consumidor. No usa temporizadores de ejecución.

Antes de leer las fuentes se comprueba si cualquiera de los tres destinos del
caso existe, incluidos enlaces rotos. La carpeta del caso se reserva con `mkdir`
exclusivo y los archivos con `xb`. Tras un fallo se retiran archivos parciales y
directorios creados por esa ejecución. Los contenedores preexistentes y las
reservas de otro escritor se conservan. La publicación no es una transacción
atómica entre los seis archivos; la limpieza cubre excepciones de la ejecución,
no la terminación abrupta del proceso.

Dos raíces producen manifest y Parquet byte-idénticos. En el permiso sólo cambia
`approved_root`; en la auditoría sólo cambia el hash derivado del permiso.

## Diagnósticos

Todos los errores controlados llevan `CONVERT_RCAEVAL_` con sufijo:
`CASE_ID`, `AUTHORIZATION`, `PURPOSE`, `SCOPE`, `OUTPUT`, `EXISTS`, `SYMLINK`,
`INPUT`, `INPUT_LIMIT`, `ROW_LIMIT`, `MANIFEST`, `SOURCES`, `WINDOW`, `SCHEMA`,
`PARQUET` o `IO`. Los detalles son constantes, sin valores provenientes de las
fuentes. Los errores de argumentos usan el diagnóstico estándar de argparse.

## Pruebas

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Los 24 métodos de prueba crean exclusivamente fixtures sintéticos y carpetas
temporales dentro de `convert_rcaeval/tests/`, eliminadas al terminar. Se invoca
literalmente `PilotPermit.from_document(json.loads(permit_bytes))` y después
`project_manifest(permit)` del paquete instalado. La CLI se prueba con `main()`
en proceso, sin subprocess. Se cubren ambos propósitos, rechazos, identidad de
bytes, unidades, hashes, determinismo, destinos ocupados con sentinel de lectura,
fallos parciales en las seis escrituras y una colisión de creación exclusiva.
Los umbrales de tamaño/filas se reducen mediante mocks. En Windows sin permiso
para crear symlinks se simula `Path.is_symlink` para ejercitar el rechazo.
