# Reporte de pruebas del exportador

## Validación 0.2.0 (solo sintética)

Se ejecutó `python -m unittest discover -s tests -t .`: **58 pruebas, todas OK**
(1.701 s en esta ejecución). Son las 40 anteriores y **18 nuevas**:

- `tests/test_export_guards.py`: 14 pruebas de bloqueo de memoria (sin llamadas HTTP a
  Jaeger, incluido el sondeo), igualdad con el umbral, memoria desconocida y límites
  efectivos por defecto, medidas inválidas, contador de reinicios, última terminación,
  reemplazo de pod, error de snapshot, errores de sondeo/recolección, ceros de logs,
  conteos truncados, fallo Loki sin inventar ceros y validación del parámetro CLI.
- `tests/test_anonymity.py`: 4 pruebas del recorrido de código/tests/documentos,
  términos construidos por partes sin distinción de mayúsculas, asociaciones
  servicio/escenario en ambos órdenes y en varias líneas, y topología neutra permitida.

**Prueba de la prueba:** se añadió temporalmente al README una etiqueta restringida.
Se ejecutó el test de recorrido y falló (1 prueba, 1 fallo), identificando README como
infractor. Se retiró esa línea; la suite completa posterior pasó. No se conservó la
infracción ni se debilitó la comprobación para obtener el resultado positivo.

Las pruebas anteriores se adaptaron para crear sus temporales dentro del proyecto y
simular la indisponibilidad de endpoints sin red. No se ejecutó kubectl real, no se
levantaron port-forwards y no se generaron ni regeneraron casos reales. El wrapper
conserva su política original. El umbral 0.7 es a priori: no se calibró con datos reales.

Los apartados siguientes son el reporte histórico de 0.1.x. Sus resultados, versiones
y menciones al antiguo esquema de señales ausentes se conservan como antecedentes;
no describen una nueva ejecución con 0.2.0.

> **ADVERTENCIA: estas corridas son de DESARROLLO, no de calibración ni de evaluación.**
> No se debe ajustar ningún umbral, límite ni regla a partir de `case-dev0001` ni de
> `case-dev0002`. Sirven solo para comprobar que el exportador funciona contra el
> clúster real.

Entorno:

* Docker Desktop (1 nodo), namespace `online-boutique`.
* Prometheus 3.16.0, Loki 3.7.9 y Jaeger 2.11.0 (all-in-one, almacenamiento en memoria).
* Kubernetes v1.36.1.
* Python 3.14.

Las corridas se hicieron el 2026-11-06, entre las 01:00 y las 01:03 UTC.

## 1. Pruebas automáticas (sin clúster)

`python -m unittest discover -s tests -t .` → **40 pruebas, todas OK** (unos 7 s).

* **Wrapper de kubectl (`tests/test_kube_wrapper.py`).**
  * Se intentó `apply` y `delete`: los dos lanzan `ForbiddenKubectlVerb`, y el runner
    (el sustituto de `subprocess.run`) registra **cero** invocaciones.
  * Lo mismo con más de 30 verbos no permitidos, incluidos `patch`, `edit`, `exec`, `cp`,
    `create`, `replace`, `scale`, `rollout`, `port-forward`, `version`, variantes en
    mayúsculas y la cadena vacía.
  * También se rechazan los flags bloqueantes (`--watch`, `logs -f`).
  * Una prueba estática con AST verifica que ningún módulo, salvo `kube.py`, importa
    `subprocess` ni usa `os.system` o `os.popen`.
* **Unitarias (`tests/test_units.py`).** Cubren:
  * `ventana_limpia`: falla sin datos; con el flag explícito queda en `false`; la
    igualdad exacta no cuenta como limpia; el solapamiento se detecta antes y después.
  * Las regex de identidad de pods.
  * La topología: la arista no desplegada queda excluida aunque no esté en el archivo.
  * La agrupación de eventos.
  * La paginación de Loki: duplicados en la frontera de página, truncamiento real, y
    exactamente el tope **sin** marcarlo como truncado (este caso destapó un bug, ya
    corregido).
  * La agregación de trazas: fases, errores, percentiles, deduplicación por traceID y
    ausencia de campos de spans crudos.
* **Fixtures sintéticos y `--dry-run` (`tests/test_dry_run.py`).** Ejecutan la CLI
  completa con los backends de `rca_exporter/synthetic.py`, que tienen forma realista y
  datos neutros. Comprueban:
  * que se generan los 7 archivos y que el sha256 y el tamaño de cada uno coinciden con
    el manifiesto;
  * que no queda ninguna carpeta temporal;
  * el código 3 sin `--other-injections`, `--overwrite`, el `case_id` inválido y la
    exclusión forzada de `loadgenerator`, `redis-cart` y `jaeger`;
  * que `--dry-run` no invoca kubectl (pasa aunque `--kubectl` apunte a un binario
    inexistente);
  * que la verificación previa contra puertos cerrados falla con instrucciones de
    port-forward, sin escribir nada.

## 2. Corridas reales

Los parámetros se pasaron solo por línea de comandos. La única diferencia entre las dos
corridas fue el caso:

```
python -m rca_exporter --case-id <caso> --t-inject <t> --pre-seconds 120 --post-seconds <p> \
  --other-injections <t del otro caso> --topology-file fixtures/topologia-ejemplo.txt --output-dir runs_dev
```

| | case-dev0001 | case-dev0002 |
|---|---|---|
| Ventana | PRE 120 s / POST 240 s (360 s) | PRE 120 s / POST 280 s (400 s) |
| Versión del exportador | 0.1.0 (ver §4) | 0.1.1 (final) |
| Tiempo total (manifiesto) | 9.6 s (10.0 s de reloj) | 6.3 s (6.7 s de reloj) |
| · Prometheus (380 consultas) | 4.8 s | 4.1 s |
| · Jaeger | 3.9 s | 0.9 s (no había trazas) |
| · Loki / kubectl / escritura | 0.35 / 0.44 / 0.05 s | 0.46 / 0.57 / 0.10 s |
| Peticiones HTTP / bytes recibidos | 443 / 31.0 MB | 503 / 2.9 MB |

### Tamaños de archivo (bytes)

| Archivo | case-dev0001 | case-dev0002 |
|---|---:|---:|
| metrics.json | 194 017 | 196 755 |
| logs.jsonl | 2 478 554 (5 217 líneas) | 4 474 709 (10 275 líneas) |
| traces_agg.json | 18 112 (32 aristas, 1 752 trazas únicas) | 6 497 (0 aristas) |
| k8s_state.json | 16 847 (18 grupos de eventos) | 16 265 (17 grupos de eventos) |
| ip_to_service.json | 4 560 | 4 560 |
| missing_signals.json | 2 704 | 3 785 |
| manifest.json | 8 595 | 8 596 |
| **Total de la carpeta** | ≈ 2.7 MB | ≈ 4.6 MB |

### Límites y truncamientos

* **Loki.** Página de 1000 líneas, tope de 20 000 por servicio. **No se truncó nada.**
  El servicio con más líneas tuvo 3 340 (dev0001) y 3 703 (dev0002). Ninguna línea
  superó 8192 bytes.
* **Jaeger.**
  * dev0001: tramos de 60 s con límite de 1000 trazas.
  * dev0002: tramos de 30 s con límite de 300 trazas.

  **Ningún tramo llegó al límite.**
* **Prometheus.** Paso de 15 s. En uno de los servicios de dev0001 se detectaron 3 pods
  en la ventana, y 2 en uno de dev0002. Se incluyeron todos y se marcó `most_recent`.
* `any_truncated = false` en ambos manifiestos.

### `ventana_limpia`

* **case-dev0001: `true`.** La otra inyección está a +743 s, por encima de la separación
  mínima PRE+POST = 360 s, así que las ventanas no se solapan.
* **case-dev0002: `true`.** La otra inyección está a −743 s, por encima de la separación
  mínima PRE+POST = 400 s.

El detalle de cada comparación está en `manifest.json → ventana_limpia_detalle`. Estas
ventanas de desarrollo son más cortas que las de campaña. Con PRE = POST = 720 s, la
separación mínima sería 1440 s, y estas dos inyecciones, separadas por 743 s, **no**
darían una ventana limpia.

### Qué reveló `missing_signals.json`

**case-dev0001** (11 entradas):

* `jaeger/unavailable` ×3: son los tres servicios no instrumentados, como pide la
  especificación. No se marcan como "normal".
* `loki/no_lines_in_phase` ×7: hubo servicios sin ninguna línea de log en alguna fase
  (6 en POST y 1 en PRE). Algunos servicios apenas emiten logs, así que no es
  necesariamente una anomalía.
* `kubectl/events_possibly_expired` ×1: la exportación empezó 3 602 s después del inicio
  de la ventana, por encima del TTL de eventos de 3 600 s. Los eventos más antiguos de la
  ventana pueden haberse purgado. Aun así se recuperaron 18 grupos de eventos.

**case-dev0002** (15 entradas):

* `jaeger/unavailable` ×3, igual que en dev0001.
* `jaeger/no_data` ×7 y `jaeger/no_traces_any_service` ×1: **ningún servicio
  instrumentado tiene trazas en la ventana**. La causa está identificada: el reinicio del
  backend de trazas descrito en §3, que borró todas las trazas almacenadas. El exportador
  lo refleja como dato ausente y no inventa nada.
* `loki/no_lines_in_phase` ×4 (3 en POST y 1 en PRE).

## 3. Incidente durante las pruebas: reinicio de Jaeger causado por el exportador

1. **Qué pasó.** La primera corrida de case-dev0001, con límites de 60 s / 1000 trazas
   por tramo, descargó unos 31 MB de trazas. Al empezar la siguiente corrida, el pod de
   Jaeger (`monitoring/jaeger`) se reinició a las 01:01:20 UTC por superar su límite de
   memoria de 768Mi.
2. **Consecuencias.**
   * Jaeger guarda las trazas en memoria, así que perdió **todas** las trazas
     almacenadas, incluidas las de ambas ventanas de desarrollo.
   * El port-forward de Jaeger murió.
   * Esa corrida terminó con el código 5 (error del API de Jaeger), y el siguiente
     intento con el código 4 (falla la verificación previa). Gracias a la escritura
     atómica, **ninguno de los dos dejó una carpeta parcial**, y `case-dev0001` quedó
     intacto.
3. **Qué hice.**
   1. Volví a levantar el port-forward de Jaeger, un comando no mutante.
   2. Bajé los límites por defecto a 30 s / 300 trazas por tramo.
   3. Hice que un fallo de Jaeger a mitad de la recolección quede en `missing_signals`
      en lugar de abortar la exportación.
   4. Añadí la señal `no_traces_any_service`.

   No se modificó ningún recurso del clúster.
4. **Riesgo para la campaña.** Exportar es lectura pura, pero con Jaeger en memoria y al
   borde de su límite, una consulta grande puede tumbarlo y borrar trazas que todavía no
   se exportaron. Recomiendo:
   * exportar cada caso poco después de que cierre su ventana;
   * no subir `--jaeger-limit-per-chunk`;
   * valorar más memoria o almacenamiento persistente para Jaeger. Es una decisión de
     infraestructura que queda fuera del alcance del exportador.

## 4. Diferencias de versión entre las dos carpetas

`case-dev0001` se generó con la versión 0.1.0 y no se regeneró: sus trazas ya no
existen en Jaeger y sus eventos estaban por expirar, así que regenerarlo habría
reemplazado datos reales por vacíos. En sus agregados de trazas hay dos diferencias con
la versión final 0.1.1:

* la etiqueta de raíz es `__entry__` en vez de `__root__`;
* la exportación de telemetría figura con destino `traceservice`. En la 0.1.1 se
  identifica como `jaeger` y se excluye.

`case-dev0002` se generó con la 0.1.1. Durante el reemplazo con `--overwrite`, OneDrive
bloqueó la carpeta y el intento falló. Por eso el escritor ahora reintenta y, si aun así
falla, limpia la carpeta temporal antes de terminar. La corrida definitiva terminó bien.
