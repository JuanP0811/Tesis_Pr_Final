# B0-MM 1.1.0

`b0_mm` es el único baseline B0 oficial. Usa métricas del contrato congelado,
reglas estructuradas de Kubernetes, agregados de trazas y la topología declarada.
No usa LLM, red, clúster, azar ni desempate arbitrario entre servicios. Integra
desempate por evidencia temporal y topología. No modifica las
variantes `b0_core`, `b0_k8s` ni `b0_dtf`.

## Ejecución exacta

Desde `b0_campana/mm/`, con rutas de entradas dentro de `b0_campana/` y salidas
dentro de `mm/`. Los padres de las salidas deben existir. Sustituir los nombres
de ejemplo por las entradas del experimento:

```bash
../.venv/Scripts/python.exe -B -m b0_mm diagnose --run-dir ../RUN --cases-dir ../CASES --case-id case-001 --out-dir ./salida_caso

../.venv/Scripts/python.exe -B -m b0_mm freeze create --out ./freeze_mm.json --localization-freeze ../F0.json --diag-freeze ../F1.json --dtf-freeze ../F2.json --run-dir ../RUN

../.venv/Scripts/python.exe -B -m b0_mm freeze verify --freeze ./freeze_mm.json --localization-freeze ../F0.json --diag-freeze ../F1.json --dtf-freeze ../F2.json --run-dir ../RUN

../.venv/Scripts/python.exe -B -m b0_mm batch --run-dir ../RUN --cases-dir ../CASES --out-dir ./salida_batch --freeze ./freeze_mm.json --localization-freeze ../F0.json --diag-freeze ../F1.json --dtf-freeze ../F2.json

../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

`batch` también admite ejecución sin los cuatro argumentos de freeze. Si se
especifica `--freeze`, los otros tres son obligatorios y se verifica todo antes
de crear el directorio de salida. No se crea automáticamente un freeze de
evaluación: el investigador debe crearlo antes de evaluar y conservar sus
entradas F0/F1/F2 y el run asociado.

`diagnose` crea `<ID>.diagnosis.json` y `<ID>.result_b0.json`. `batch` crea:

* `diagnoses/<ID>.diagnosis.json`;
* `results/<ID>.result_b0.json` (documento del agente, denominado lógicamente
  `result_b0.json` por caso);
* `diagnoses_aggregate.json`: diagnósticos, contadores por estado y casos fallidos;
* `mm_components.json`: componentes de todos los servicios de cada caso exitoso
  y auditoría de trazas.

Create-only: `--out-dir` no debe existir; `--out` no debe existir. Segunda
ejecución sobre la misma salida: exit 2. Un caso inválido en batch se registra
con código específico (`RATIONAL_INVALID`, `INPUT_MISSING`,
`INPUT_INCONSISTENT`, `TOPOLOGY_HASH`, etc.), continúa el siguiente, sin
reintentos ni borrados. Tras procesar todos los casos y escribir los agregados,
el batch imprime en stdout un JSON con `counts`, `failed_cases` y
`status`: `OK` y exit 0 sin fallos; `PARTIAL` y exit 2 si falla algún caso.
Los errores de entrada/salida del comando y las discrepancias de freeze dan
exit 2. `freeze verify` devuelve `{"status":"OK"}` o
`{"status":"MISMATCH","differences":[...]}`. Un freeze ilegible da `ERROR` y 2.

## Entradas y procedencia

Por caso se leen únicamente:

* `RUN/pilot/<ID>/ranking_decision_v2.json` y `heuristic_findings_v2.json`;
* `RUN/k8s/<ID>.json`;
* `RUN/predictions/<ID>.prediction.json`, variante `b0_k8s`;
* `CASES/<ID>/traces_agg.json`, `missing_signals.json`, `manifest.json`;
* `mm/topology/topologia.txt`.
* Opcionalmente, `RUN/convert/inputs/<ID>/<ID>_metrics.parquet` y
  `<ID>_experiment_manifest.json`: tabla ancha con `time`, `<servicio>_cpu` y
  `<servicio>_mem`, y `temporal_policy.reference`/`analysis` con `start`/`end`.

El parquet se lee desde bytes con `pyarrow.BufferReader`. Si ambas entradas son
utilizables, se registran sus SHA-256 bajo `inputs_sha256.metrics` y
`inputs_sha256.experiment_manifest`. Si falta alguna, es ilegible o no permite
calcular onsets, se usa `onsets={}` y ambos aportes topológicos quedan en cero;
se conserva el diagnóstico por trazas. No se registran hashes parciales.

Del manifest de `CASES` solo se utiliza `topology_file_sha256`; se calcula además el hash
del archivo para auditoría. El hash de topología se valida después de
normalizar CRLF a LF, contra el perfil y cada manifest. La procedencia
`inputs_sha256.topology` conserva el hash de los bytes realmente leídos, de modo
que una copia CRLF aceptada tendría un hash de procedencia distinto. Manifest
ausente, ilegible o discrepante: `MmError("TOPOLOGY_HASH")`.

La creación/verificación de freeze lee además F0/F1/F2, `RUN/summary.json`,
`RUN/predictions_aggregate.json` y cada `.py` de `mm/b0_mm/`. Congela hashes de
esos archivos, perfil y topología. Cambiar código, perfil, topología, freeze
antecesor o resumen del run exige un nuevo freeze. README, informe, tests y
fixtures no forman parte del snapshot de código del paquete.

Los imports de los hermanos se resuelven desde `__file__`, añadiendo
`<raíz>/combine`, `diagnose`, `dtf` y la raíz a `sys.path`. Se reutilizan
`b0_combine.bands.make_bands` y los adaptadores de entidades del contrato de
`b0_diagnose.rules`. No se importa ni se lee el núcleo. Solo biblioteca
estándar, esas bibliotecas locales y `pyarrow` (versión verificada: 21.0.0).

## Perfil y reglas congeladas

Toda constante de decisión, vocabulario, límites y plantillas se declara en
`b0_mm/profile.py:MM_PROFILE`. `profile_sha256()` aplica SHA-256 al JSON
canónico UTF-8, claves ordenadas y separadores `(',', ':')`. Los umbrales
de trazas se comparan usando `Fraction(str(x))`; onset utiliza `Fraction(x)`
literalmente. El redondeo a seis decimales solo afecta
a la presentación, nunca a la decisión.

| Regla/componente | Condición | Resultado |
|---|---|---|
| Evaluabilidad | Estado del servicio `available`, al menos una arista cuyo destino sea el servicio, sin degradación global | `assessable`; de lo contrario `not_assessable`, no salud |
| Exclusión | Operación contiene `grpc.health.v1.Health` | No participa en TR-LAT, TR-ERR ni D_trace |
| Muestra | PRE y POST tienen al menos 30 llamadas | Arista calificada por tamaño muestral |
| TR-LAT | `(post90-pre90)/(post90+pre90)` ≥ 1/5 y aumento ≥ 1 ms | Grado 1, 2 o 3 por cortes 1/5, 2/5, 3/5; denominador cero no aporta latencia |
| TR-ERR | Incremento de tasa ≥ 1/20 y al menos 3 errores POST | `F_trace=1` |
| A | Máximo A de entidades métricas elegibles y máximo grado TR-LAT entrante | `A=max(A_metrics,A_trace)` |
| T_trace | Alguna latencia propia TR-LAT | Bit de persistencia de latencia propia original |
| T_topology | Evidencia local, onset propio y al menos un caller con evidencia y onset comparable; onset propio estrictamente anterior a todos los comparables | Bit de precedencia temporal |
| T | Combinación OR | `max(T_trace,T_topology)` |
| F | Evidencia K8s `f_flag` o errores TR-ERR | `F=min(1,F_k8s+F_trace)` |
| D_trace | Servicio evaluable con A>0 o F=1; caller topológico con arista observada degradada y A≤1, F=0, T_trace=0 | Bit original, calculado antes de combinar topología |
| D_topology | Evidencia local y algún caller con evidencia local | Bit topológico, sin exigir arista observada de trazas |
| D | Combinación OR | `max(D_trace,D_topology)` |
| Elegibilidad | A>0 o F>0 | Entra en bandas; los demás van a `unranked` |
| Score | Pesos originales | `10A+3F+2T+D`, máximo 36 |

La evidencia local para topología es el mismo `A>0 or F>0` ya calculado,
incluidos los aportes existentes de métricas, Kubernetes y trazas. Se conservan
`T_trace`, `D_trace`, `T_topology`, `D_topology`, `callers_checked` y
`trace_status` en el desglose. `onsets=None` o `{}` desactiva ambos bits
topológicos para mantener compatibilidad con llamadores anteriores. Un mapa
no vacío con todos sus valores `None` permite D_topology, pero no T_topology,
conforme a la regla literal: D no depende del onset.

Onset usa únicamente señales cpu/mem enlazadas por `finding_refs` locales de
entidades elegibles a hallazgos `triggered` del mismo servicio con dirección
`increase`/`decrease`; nunca usa `derived_refs`. Exige tres muestras PRE,
desviación estrictamente mayor que 3×MAD y dos muestras consecutivas desviadas.
Con MAD cero exige efecto simétrico de al menos 1/5 y cambio en la dirección
indicada. Ventanas semiabiertas `[start,end)`, mínimo onset entre señales.
Se calculan onsets para todos los candidatos del perfil; la evidencia local
de `compute_components` se limita a los servicios de la predicción.

La duración de una arista es la del span de servidor del **destino**. Se
incluyen spans raíz (`__root__`) para A/T/F; una fuente raíz no genera D,
porque no es un caller de la topología de candidatos. Un servicio con solo
aristas de salud puede satisfacer la condición estructural de evaluabilidad,
pero esas aristas no dan evidencia ni califican para auditoría.

`available=false`, `partial=true` o `reliable=false` en el nivel superior
deshabilitan toda evidencia de trazas y añaden `TRACES_DEGRADED`. Claves ausentes
no objetan la disponibilidad (exportadores antiguos). `edges=[]` deja todos
los servicios no evaluables. Un servicio evaluable con pocas llamadas puede
no tener evidencia: esa ausencia tampoco prueba salud.

Auditoría: `edges_total` cuenta todas las aristas, incluidas sondas;
`edges_qualified` cuenta aristas de servicios evaluables no excluidas que
superan ambos mínimos de count; `edges_triggered` cuenta aristas que disparan
al menos una de las dos reglas (no duplica una arista con ambas). Denominador
de latencia cero no impide evaluar errores si hay counts suficientes.

### Justificación de constantes

* Cortes 1/5, 2/5 y 3/5: los proporcionados para el grado A del núcleo.
* 30 llamadas: tamaño mínimo para que p90 sea estable en esta regla congelada;
  no supone una garantía estadística universal.
* 1 ms: por debajo se considera resolución de reloj, no degradación.
* Sondas de salud Kubernetes: no son tráfico de negocio y se excluyen.
* Errores: incremento mínimo de cinco puntos porcentuales y tres eventos,
  conforme al perfil definido por el investigador.

## Tipos

Se registran todas las evidencias de tipos que cumplen sus condiciones, y se
elige el primero de la siguiente tabla. Los demás son `secondary_types` en
ese mismo orden. Ausencia de tipo: `unknown`.

| Precedencia | Tipo | Evidencia citada |
|---|---|---|
| 1 | `oom_killed` | K2 triggered y terminación `OOMKilled`: K2 |
| 2 | `crash_loop` | K3 o K1 triggered, o K2 triggered con terminación no OOM: reglas aplicables |
| 3 | `memory` | Señal mem en observación de entidad elegible, unida por finding_refs a hallazgo triggered: `V2.LA.NATIVE_SHIFT[mem]` |
| 4 | `cpu` | Igual para cpu: `V2.LA.NATIVE_SHIFT[cpu]` |
| 5 | `network_loss` | F_trace=1 sin evidencia de ninguno de los cuatro tipos anteriores: TR-ERR |
| 6 | `network_delay` | T=1, F_trace=0 y sin los cuatro tipos anteriores: TR-LAT |

K4 y K5 no determinan tipo. La lista de razones CrashLoopBackOff está en el
perfil; K3 triggered basta para tipar según la regla solicitada, sin exigir
otra coincidencia de texto.

Razón mecanística: latencia o errores con saturación propia cpu/mem o fallo
de contenedor se explican primero por esa causa. Los tipos de red son
**residuales**; su validez causal no está probada. No se incluyen como
secundarios cuando no cumplen su condición residual.

## Decisión, agentes y empates

Bandas por score mediante la biblioteca hermana. Banda superior unitaria:
`diagnosed` con tipo, `localized_only` con `unknown`. Empate superior:
`abstained/TOP_BAND_TIE`; sin elegibles: `abstained/NO_ELIGIBLE_CANDIDATE`.
La variante registra `TOP_PRIORITY_TIE`, equivalente al empate del diagnóstico.

La salida del agente aplana bandas hasta un máximo de tres candidatos.
**El orden lexicográfico dentro de una banda empatada no tiene significado
de ranking ni resuelve la causa raíz. La evaluación de B0 con empates usa
las reglas por bandas, no la posición.** `rank_min`/`rank_max` preservan el
tamaño completo de la banda aunque el límite de tres corte su representación.
`tie_group` identifica la banda completa; `selected_service` sigue siendo null
en empate y `diagnosis.confidence` también.

`confidence=round(total/36,6)` es **prioridad normalizada, no probabilidad**.
Los hallazgos métricos elegibles referenciados, K8s y trazas aportan registros
con ids `ev-` + 16 hex SHA-256 de su contenido canónico sin el propio id.
Duplicados idénticos se deduplican. K4/K5 y reglas no disparadas son `context`;
los demás hallazgos disparados son `support`. Un K4 puede contribuir a f_flag
en el driver y aun así se muestra como contexto, conforme al contrato pedido.

Se proyectan solo magnitudes y campos estructurados: no se copian mensajes,
eventos libres, notas ni detalles. `missing_signals` conserva únicamente
source/signal/reason. Las plantillas españolas son fijas. Salidas canónicas:
claves ordenadas, indentación 2, UTF-8 sin escape ASCII, sin NaN y con LF final.
No hay relojes ni rutas absolutas en las salidas.

### Forma no verificada contra los agentes

Se implementa y prueba el mínimo de `evaluar_online.validate` descrito en el
enunciado; no se ha leído ni ejecutado ese evaluador ni resultados privados.
`agent_runs={}` cumple dict/list, sin inventar una ejecución de LLM.
En cada evidencia `kind`, `window`, `comparisons`, `relation`, `entity` y
`truncated` quedan **null**: forma no verificada contra los agentes.
`signal` usa la lista de señales del contrato métrico y es null para las otras
modalidades. `provenance` es un objeto local regla/versión/hash y, para trazas,
origen/operación. No se ha verificado la forma exacta de `signal`, `data`,
`caveats`, `provenance`, `agent_runs` o `evidence_roles` contra agentes reales;
se usa la proyección explícita mínima. Ver `INFORME_mm.md`.

## Alcance y limitaciones

* Las trazas siguen usando agregados PRE/POST sin persistencia por bloques.
  La precedencia temporal topológica utiliza las series métricas opcionales.
* `adservice`, `cartservice` y `shippingservice` no emiten spans en este entorno:
  no evaluables, **no sanos**. El código usa el estado declarado por cada caso.
* D_trace puede disparar pocas veces: un caller con latencia propia tiene
  T_trace=1 y deja de ser solo síntoma. D_topology ofrece el aporte adicional.
* La regla de precedencia temporal está integrada en b0_mm sin importar DTF.
  F2 sigue siendo procedencia del freeze, no evidencia de diagnóstico.
* El universo proviene exclusivamente de bandas ∪ unranked de b0_k8s;
  dependencias ajenas a candidatos y servicios externos no se puntúan.
* Las pruebas de formato, ausencia/disponibilidad y topología usan documentos
  y tablas sintéticos propios; no se usan para probar acierto causal real.
* Los tests usan `tempfile.mkdtemp(dir=mm/tests/_tmp/)`, limpian sus propios
  temporales y verifican hashes de fuentes locales antes y después. No hay
  validación online ni contra un clúster. Resultado: 66 pruebas pasando;
  detalle de ajustes heredados y alcance en `INFORME_mm_topologia.md`.
