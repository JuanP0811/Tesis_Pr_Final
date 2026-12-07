# rcaeval_to_case

Conversor aislado de cuatro archivos crudos de RCAEval a seis archivos compatibles
con el formato del exportador. Usa únicamente biblioteca estándar y `pyarrow`.
No requiere red, clúster ni paquetes de producción. No instala dependencias.

## Uso

Desde la carpeta que contiene `rcaeval_to_case/`:

```console
python -m rcaeval_to_case build --case-dir DIR --case-id case-0001 --out-dir OUT
```

Desde Python:

```python
from rcaeval_to_case import build_case

build_case("DIR", "OUT", "case-0001")
```

`DIR` debe contener `case-0001_metrics.parquet`, `case-0001_logs.parquet`,
`case-0001_traces.parquet` y `case-0001_experiment_manifest.json`. El prefijo se
toma de `case_id`, independientemente del nombre de `DIR`.

`OUT` no debe existir y su directorio padre debe existir. Se crea exclusivamente
para esta ejecución; cualquier error posterior a su creación elimina toda la
carpeta de salida. Una salida preexistente permanece intacta. La función devuelve
`None` al terminar correctamente y propaga las excepciones; la CLI devuelve 0 si
termina correctamente o 1 con un mensaje en stderr si la conversión falla.

## Archivos generados

- `manifest.json`: identificador del caso y hash de topología literal.
- `metrics.json`: ventana y los diez candidatos; solo CPU y memoria, NaN/null
  como null, columnas ausentes como listas de puntos vacías.
- `logs.jsonl`: todas las filas en orden, sin filtros ni normalización; segundos
  convertidos a nanosegundos mediante multiplicación entera y escritos como texto.
- `k8s_state.json`: únicamente `events_grouped: []`.
- `traces_agg.json`: aristas por llamada y fase, índice de padres por traza,
  percentiles lineales en milisegundos, estados de instrumentación.
- `missing_signals.json`: tres servicios no instrumentados y advertencia de
  ausencia histórica de telemetría Kubernetes.

`frontendservice` se normaliza exclusivamente en `serviceName` de las trazas.
Los campos Kubernetes quedan deliberadamente vacíos. Las aristas se ordenan por
origen, destino y operación; cada una incluye PRE y POST, incluso sin muestras.

## Pruebas

Desde `rcaeval_to_case/`, ejecutar exactamente:

```console
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Las pruebas crean todos sus parquets y manifiestos en código dentro de carpetas
temporales bajo este paquete, que limpian al terminar. Comprueban el esquema
completo mediante igualdad de objetos esperados, unidades, límites temporales,
filtrado, percentiles, CLI, determinismo y rollback real e inyectado. No emplean
`subprocess`, red, clúster ni datos reales.

Consultar `INFORME_rcaeval_to_case.md` para decisiones y ambigüedades.
