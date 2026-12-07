# ejecutor_campana — 0.4.1

Ejecutor de fallos para Online Boutique. Biblioteca estándar, Python ≥3.9.
Contexto fijo `docker-desktop`, namespace fijo `online-boutique`. `run` y
`restore` usan subprocesos reales solo con `--confirm-real`; sin la bandera
imprimen comandos orientativos y terminan con **código 2**, sin acceder al plan,
al clúster ni a los endpoints.

La verificación de esta versión se hizo con dobles: CLI como subproceso,
kubectl falso, módulo exportador falso y HTTP en loopback. El usuario debe
realizar la validación operativa posterior. Véase [INFORME_V1.md](INFORME_V1.md).

## Procedimiento exacto (PowerShell, desde esta raíz)

Sustituir la carpeta del exportador y el archivo de topología por los reales.
`--exporter-dir` no tiene valor por defecto y es obligatorio en ejecución real
y para que preflight pase. Se acepta también el alias antiguo `--exportador-dir`.
El Python del ejecutor debe poder lanzar `python -B -m rca_exporter` en esa
carpeta; el ejecutor no importa ese paquete.

### 0. Preparación de rutas y endpoints

```powershell
$exporter = 'C:\RCA\exportador'
$topology = 'C:\RCA\topologia.txt'
$private = 'C:\RCA\privado'
$pilot = 'C:\RCA\casos_piloto'
$cases = 'C:\RCA\casos'
New-Item -ItemType Directory -Force $private, $pilot, $cases | Out-Null

$common = @('--exporter-dir', $exporter, '--kubectl', 'kubectl',
  '--campana-dir', '.\campana', '--topology-file', $topology,
  '--prometheus-url', 'http://localhost:9090',
  '--loki-url', 'http://localhost:3100', '--jaeger-url', 'http://localhost:16686')
$pilotPaths = @('--registro-privado', "$private\verdad_piloto.jsonl",
  '--output-dir', $pilot, '--estado-out', "$private\estado_piloto.json")
$realPaths = @('--registro-privado', "$private\verdad.jsonl",
  '--output-dir', $cases, '--estado-out', "$private\estado.json")
$signal = @('--signal-baseline', "$private\signal_baseline.json", '--require-clean-window')
```

Las salidas deben estar fuera de OneDrive. El registro privado y el estado
deben estar fuera del árbol de casos; deben conservarse con el plan original
para reanudar. El acceso al clúster y los port-forward locales se preparan por
fuera del ejecutor. Preflight comprueba el contexto **actual** además de que
todas las órdenes fijan explícitamente el contexto y el namespace; no cambia
la configuración de kubectl.

### 1. Preflight de solo lectura

```powershell
python -B -m ejecutor preflight @common @pilotPaths
$LASTEXITCODE  # debe ser 0
```

Imprime PASS/FAIL por comprobación y continúa después de una falla para dar
el diagnóstico completo. No acepta ni carga planes. Verifica contexto,
namespace Active, tres Deployments base (límites, requests.memory, estrategia y env), pods
Running/Ready, loadgenerator, ausencia de StressChaos, CRD, forma de pods y
ReplicaSets con fechas UTC, endpoints, métricas numéricas, `rca_exporter --help`,
topología y directorios existentes/escribibles. La prueba de escritura crea
y borra un temporal en cada carpeta. OneDrive produce aviso **FAIL** y código 1.
Una puerta adicional rechaza cualquier comando kubectl que no sea de lectura.

### Consultas de memoria y diagnóstico de series (0.3.1)

Las dos consultas de `container_memory_working_set_bytes` ya no exigen
`container!="",container!="POD"`. La fuente local
`campana/parametros-campana.json`, campo `memoria_prometheus.nota_metrica`,
documenta que las series de este clúster ya son totales por pod y carecen de
`container` e `image`. Se conservan `max` y la conversión a MiB para
currencyservice, con `namespace="online-boutique"` y `pod=~"currencyservice-.*"`.
Jaeger conserva `sum by (namespace,pod)` y `pod=~"jaeger.*"`, en cualquier
namespace. Su consulta de límites de kube-state-metrics permanece idéntica,
incluidos `resource="memory",unit="byte"`; no tenía filtro `container`.

Solo si una comprobación de métricas de preflight falla, se consultan y cuentan
las **series crudas**, sin agregación ni conversión, de la misma métrica con
únicamente el selector de pod: se relaja `namespace` para currencyservice y
`resource`/`unit` para los límites. En memoria de Jaeger ya no quedan filtros
adicionales que quitar. El FAIL incluye el conteo y el texto de cada consulta
de diagnóstico. Si ese conteo es cero, también se cuenta la métrica sin ningún
selector. Así se diferencia la presencia de series con otras etiquetas de
`0 series ni siquiera sin ese filtro` (sin datos de esa métrica en el instante
consultado; no prueba su ausencia histórica). Si el diagnóstico falla, se
informa como no disponible y se conserva el error original, sin inventar cero.
El diagnóstico no sustituye valores ni permite aprobar una comprobación fallida.

Las respuestas ambiguas (varias series para el `max` de currencyservice o
claves namespace/pod repetidas en las agregaciones de Jaeger) se rechazan.
Los pods de Jaeger en namespaces distintos se emparejan por namespace/pod.
No se añaden peticiones en el camino exitoso ni en fallos de `run`.

### 2. Planes y prueba en seco

```powershell
python -B -m ejecutor plan --seed 42 --dev-run --plan-out "$private\plan_piloto.json"
python -B -m ejecutor plan --seed 42 --plan-out "$private\plan.json"
python -B -m ejecutor run @common @pilotPaths --plan "$private\plan_piloto.json" --dev-run --limit 2
$LASTEXITCODE  # 2 es el resultado esperado de esta prueba en seco
```

El plan incorporado tiene 17 casos. Los IDs son `case-dev1001+` para el piloto
y `case-2001+` para la campaña. La prueba en seco solo muestra la secuencia
orientativa de comandos; no comprueba los backends ni simula inyecciones.

### 3. Piloto real de dos casos (a ejecutar por el usuario)

```powershell
python -B -m ejecutor run @common @pilotPaths @signal --plan "$private\plan_piloto.json" --dev-run --limit 2 --confirm-real
$LASTEXITCODE  # debe ser 0
python -B -m ejecutor preflight @common @pilotPaths
```

`--limit` positivo requiere `--dev-run` y limita los casos pendientes en esa
invocación. Revisar los dos manifests y la verdad en la ruta indicada por
`--registro-privado`. No hay ruta alternativa de verdad para pilotos.

### 4. Campaña real

```powershell
python -B -m ejecutor preflight @common @realPaths
python -B -m ejecutor run @common @realPaths @signal --plan "$private\plan.json" --confirm-real
```

Usar rutas de estado y de casos nuevas para una campaña nueva. Si ya existe
el estado, `run` exige `--resume`.

### 5. Reanudación

```powershell
python -B -m ejecutor run @common @realPaths @signal --plan "$private\plan.json" --resume --confirm-real
```

Reutilizar exactamente el mismo plan, parámetros, rutas y registro privado.
Se omiten los IDs completados; los fallos de guarda/higiene no completan el
caso. Las inyecciones observadas se persisten antes de exportar para conservar
su historia aun si se interrumpe el proceso. Si quedó una restauración pendiente,
usar primero el procedimiento siguiente. Un corte forzoso del proceso no puede
garantizar la ejecución de `finally`.

### 6. Restauración manual asistida

```powershell
# Vista orientativa, sin cambios (código 2):
python -B -m ejecutor restore
# Restauración real, a ejecutar por el operador:
python -B -m ejecutor restore @common @realPaths --confirm-real
python -B -m ejecutor preflight @common @realPaths
```

Borra solo StressChaos/NetworkChaos `inj-*`; repone memoria, env y estrategia base en los
tres Deployments, espera rollout y compara con los snapshots. No borra otros
StressChaos y no amplía la allowlist para corregir cambios ajenos (por ejemplo,
un límite CPU alterado): los diagnostica por diferencia con la base.
Si falla la restauración de un caso, la campaña se detiene y muestra comandos
manuales. Esos diagnósticos del operador pueden contener servicio/variable;
el archivo público `ejecucion.log` solo contiene ID, fase y UTC.

## Esperas, contratos y registros

* `--jaeger-memory-guard 0.7`: máximo de memoria de trabajo/límite de los pods
  de Jaeger. Consulta antes de inyectar; espera hasta `--jaeger-wait-seconds 600`,
  sondeando cada 15 s (último intervalo recortado). Registra cada proporción
  en el log privado. Datos ausentes, NaN o límites nulos son errores, nunca cero.
* La ayuda congelada `_inputs/exportador_help.txt` no declara el default de la
  guarda. `0.7` proviene de la tabla de `_inputs/exportador_README.md`.
* `--hygiene-wait-seconds 600`: misma pauta de sondeo para pods no listos o
  StressChaos/NetworkChaos residual y anotaciones de otros casos. Cada intento
  agotado lanza `HygieneNotClean` internamente; tras tres fallos se excluye el caso.
  Además descubre CRD cuyo kind termina en `Chaos` y exige vacías las listas de
  los otros tipos (por ejemplo PodChaos/IOChaos); errores de permisos/lectura
  bloquean la ejecución. Esta comprobación no elimina recursos de esos otros tipos.
  La regla de currencyservice usa edad real (>90 min) y memoria actual (>77 MiB),
   reinicia una sola vez por comprobación y vuelve a consultar los pods.
   Tras confirmar el rollout, persiste la hora Ready de currencyservice en
   `hygiene_restarts` y registra `higiene_reinicio` en el log privado con
   `restarted_service` y `ready_at`. Este evento sobrevive a `--resume`.
* `_wait_separation(entry)` sustituye `_settle` en el flujo. Espera hasta el máximo
   entre la restauración/reinicio de higiene más reciente + PRE + `--separation-margin-seconds 120` y
  último Ready + `--settle-after-ready-seconds 120`. Sin historial, toma como
  referencia el instante de higiene limpia: el primer caso también espera PRE+MARGEN.
  El helper `_settle(pods)` se conserva solo por compatibilidad de biblioteca.
* `--same-service-cooldown-buffer-seconds 120` añade el piso por mismo servicio:
  última inyección + PRE + POST + buffer. Este flag no existía en esta copia histórica.
* Se persisten `last_restored`, historial completo de intervalos (incluidos intentos)
  y última inyección por servicio. `--resume` recupera los campos faltantes desde la
  verdad privada. Una inyección/restauración sin fecha verificable bloquea el siguiente
  caso con error explícito; no se presupone historia vacía tras reiniciar.
* HTTP: `--http-timeout 5` por intento, dos intentos con pausa de 0.2 s. Los
  presupuestos de las guardas incluyen el tiempo transcurrido en consultas;
  una última consulta en curso puede sumar su timeout al límite de espera.
* Kubectl tiene timeout de proceso 180 s; `rollout status` pide 120 s al servidor.
  El exportador tiene timeout de proceso 1800 s. Los fallos se propagan a la CLI.
* ReplicaSets: se registra el snapshot previo y se espera hasta 120 s por uno
  nuevo; se admite la precisión de segundos de Kubernetes. Si el controlador
  reutiliza un ReplicaSet anterior no se inventa una hora de creación nueva:
  se aborta con diagnóstico y se restaura. Las anotaciones por intento descritas
  abajo evitan repetir la plantilla al repetir exactamente la misma mutación.

Archivos privados (append + fsync):

* `<registro-privado>`: verdad por intento que llega a la inyección/restauración,
  resultado, contaminación y valores de espera/guarda.
* `<registro-privado>.comandos.log`: argv, UTC y códigos de kubectl/exportación.
* `<registro-privado>.ejecucion.log`: UTC, caso, fase, duración desde el evento
  anterior, tipo, servicio, mediciones y códigos de resultado.
* `<registro-privado>.manifiestos/`: YAML de inyección, fuera de los casos.
* `--estado-out`: estado atómico para reanudación. No está vinculado mediante
  hash al plan; el operador debe conservar el plan original.

En la raíz de casos: `ejecucion.log` JSONL con **solo** `case_id`, `fase`,
`ts_utc`. Los casos exportados quedan en subcarpetas por ID. Los fallos temporales,
de clúster o código 4 del exportador tienen máximo dos reintentos, con restauración
del intento inyectado y piso completo. Tras el tercer fallo se registra `excluido`
y sigue el plan; la CLI devuelve 1 si hubo exclusiones. Otros códigos de exportación
mantienen su política anterior (sin reintento automático). Los reintentos internos
pasan `--overwrite`; una reanudación manual no lo añade automáticamente.

### Guarda de señal, NetworkChaos y evidencia v2

`delay` y `loss` se aceptan en planes explícitos para los tres servicios objetivo.
Usan las plantillas de `infra/`, creación de NetworkChaos como `t_inject`, eliminación
y verificación de ausencia como `t_restaurado`. El plan incorporado conserva sus 17 casos.
Para `oom`/`crashloop`, `t_restaurado` es el último Ready de los pods del servicio,
después de rollout exitoso. Un reinicio inesperado del objetivo en `delay`/`loss`
es contaminación, igual que en `cpu`/`memory`.

Antes de usar los ejemplos reales se debe aportar `signal_baseline.json`, con muestras
de una línea base sana, en **cores CPU y bytes de working set**, para cada servicio:

```json
{
  "checkoutservice": {"cpu": [0.01, 0.02, 0.015], "mem": [16000000, 17000000]},
  "currencyservice": {"cpu": [0.01, 0.02]},
  "productcatalogservice": {"cpu": [0.01, 0.03], "mem": [26000000, 28000000]}
}
```

Los números anteriores son **solo un ejemplo de formato**, no una calibración.
Los snapshots de Deployment no contienen una línea base CPU/memoria suficiente.
`run --confirm-real` exige `--signal-baseline` y valida el JSON antes de cualquier
llamada a kubectl o higiene: exige CPU para todos los servicios de los snapshots
de `--campana-dir`, y memoria para todos salvo currencyservice. Una ausencia se
informa como `falta servicio/metrica`, sin traceback; muestras vacías, no numéricas
o no finitas también abortan con el par afectado. No existe bypass de (c).
La memoria de currencyservice no se consulta ni bloquea en (c), aunque figure en
el JSON; su CPU sí se comprueba. La protección de higiene por edad >90 min o
memoria >77 MiB se conserva. Los otros servicios siguen comprobando CPU y memoria.
La prueba en seco (sin `--confirm-real`, también con `--dev-run`) no exige línea
base. En esta CLI, `--dev-run --confirm-real` es un piloto real y sí la exige.
`restore --confirm-real` no exige línea base de señal.
Se usan percentiles interpolados p0.5/p99.5 ampliados 10% hacia afuera, tres lecturas
consecutivas dentro de banda, `--signal-step-seconds 15` y
`--signal-wait-max-seconds 600`. Dos o tres lecturas fuera no abortan anticipadamente;
se permite recuperación hasta el timeout. p95/error_rate quedan a cargo del exportador.
Tras la espera se comprueban otra vez clúster y reinicios antes de inyectar.

El contrato del exportador usa `--other-intervals Tinject/Trestaurado,...`; un final
desconocido se codifica vacío (`Tinject/`). `--require-clean-window` se propaga al
exportador; su código 4 activa la política de ventana sucia.
`cola_s` se iguala a MARGEN, pues esta tarea no define otro flag de cola.

La evidencia se guarda exclusivamente en
`<carpeta-del-registro-privado>/casos/<case_id>/limpieza.json`, con los bloques
`a_temporal`, `b_cluster`, `c_senal`, versión `v2-intervalos` y estado por defecto
`no_comprobado`. No se escribe en el manifiesto público ni en su carpeta.
El historial de verdad conserva cada intento; `limpieza.json` describe el último.

Verificación independiente offline (PowerShell):

```powershell
python -B .\scripts\verificar_limpieza.py $cases --truth-log "$private\verdad.jsonl" --state "$private\estado.json" --baseline "$private\signal_baseline.json" --private-dir "$private\casos" --pre-seconds 300 --tail-seconds 120
```

Produce `informe_limpieza_v2.json` y `.md` en la carpeta privada; sale 1 si hay
datos ausentes, casos no limpios o discrepancias. Recalcula tiempos desde verdad/estado
y señal desde `metrics.json` antes de leer `limpieza`. Acepta series numéricas o pares
`[timestamp, valor]` en `services[servicio].PRE.cpu/mem` o
`services[servicio].cpu/mem.PRE` (también sin el contenedor `services`, y listas bajo
`values`). Un esquema distinto se informa como datos insuficientes, nunca limpio.
La comprobación offline de clúster usa la evidencia explícita de la verdad privada;
las series exportadas no pueden reconstruir anotaciones ni reinicios por sí solas.
El verificador offline conserva el criterio de fase 2 (incluida memoria de
currencyservice y separación desde casos, sin `hygiene_restarts`); aún no está
adaptado al criterio de fase 3 y puede informar discrepancias con la nueva evidencia.

`estado` sigue siendo una vista de los snapshots base; para comparación viva,
usar `preflight`.

## Pruebas

### Fase 3 (0.4.1)

Validación temprana, reinicio de higiene como referencia persistente y selección
de métricas se prueban en `tests/test_fase3.py`, exclusivamente con dobles y reloj
virtual. Resultados y recuentos ejecutados en
[INFORME_fase3_senal_higiene.md](INFORME_fase3_senal_higiene.md).

### Fase 2 (0.4.0)

Suite completa ejecutada en esta modificación: **159 pruebas, todas OK, 162.456 s**
(131 iniciales + 28 nuevas). La suite inicial pasó con 131 pruebas en 86.812 s.
Las adaptaciones de fixtures y de expectativas de reintento están documentadas en
[INFORME_fase2_ejecutor.md](INFORME_fase2_ejecutor.md). Se usaron únicamente dobles,
reloj virtual y el servidor HTTP loopback de los fixtures CLI existentes.

### Corrección OOM (0.3.2)

El piloto real reportado por el usuario rechazó la inyección con
`Invalid value: 64Mi: must be less than or equal to memory limit of 24Mi`.
La receta `oom` fija ahora **requests.memory y limits.memory juntos en el mismo
patch strategic merge**, ambos al valor de inyección configurable (24Mi por
defecto), junto con las anotaciones de intento. No se configura un request
independiente: siempre es igual al límite de inyección.

La restauración automática y `restore --confirm-real` reponen ambos campos
desde los snapshots de `--campana-dir`; los comandos de recuperación impresos
también incluyen ambos campos en un patch atómico. No se usan valores de memoria
base hardcodeados. La restauración automática intenta reponer la estrategia del
snapshot incluso si falla el patch de memoria de restauración. El `finally` de
campaña restaura también cuando solo llegó a aplicarse `Recreate` antes del error.
Baseline y preflight comparan además `requests_memory`, con diagnóstico base/vivo.
La vista orientativa sin `--confirm-real` usa placeholders de snapshot y no lo lee.

El doble valida el Deployment resultante tras fusionar cada patch y rechaza
`requests.memory > limits.memory` sin persistir la mutación. La prueba de receta
se ejecutó primero con producción sin corregir: **1 prueba, ERROR**, con el mismo
mensaje del piloto; después del fix: **1 prueba, OK**. Las nueve pruebas nuevas
pasaron también juntas (**10.566 s**). Suite completa de 0.3.2 ejecutada:
**131 pruebas, todas OK, 115.361 s** (122 heredadas y nueve nuevas; ninguna
prueba heredada necesitó cambiar). Véase
[INFORME_OOM_REQUESTS.md](INFORME_OOM_REQUESTS.md) para la verificación completa,
los patches literales y el alcance. El piloto real debe volver a validarlo el usuario.

```powershell
python -B -m unittest discover -s tests -t . -v
```

Pruebas heredadas intactas y nuevas pruebas en `tests/test_v1_cli.py` y
`tests/test_v1_guards.py`. Los únicos servidores HTTP de la suite escuchan
en `127.0.0.1`, con puertos temporales; no se usa un clúster ni red externa.
El informe histórico de v1 figura en [INFORME_V1.md](INFORME_V1.md).

Verificación de **0.3.1**: suite completa ejecutada con el comando de temporales
locales indicado al final: **122 pruebas, todas OK**, en **107.849 s**, con
Python **3.14.9**. Son las 113 heredadas sin cambios y nueve nuevas en
`tests/test_prometheus_queries.py`. Se amplió únicamente el fixture HTTP de
`tests/test_v1_cli.py` para admitir respuestas configurables. La prueba nueva
de compatibilidad aplica selectores y agregaciones sobre muestras sintéticas
con/sin `container`, sin ejecutar un motor PromQL real. No se ha verificado
que esta corrección haga pasar el preflight contra el clúster real; esa
confirmación corresponde al usuario. Tampoco se ejecutó con Python 3.9.

## Anotaciones de intento y piloto de reutilización (0.3.0)

Kubernetes puede reutilizar un ReplicaSet antiguo si vuelve a recibir la misma
plantilla de pod. Su `creationTimestamp` sigue siendo el original; aceptarlo
como hora de una nueva inyección sería incorrecto. Se conserva la guarda de v1
que diagnostica esta situación y aborta restaurando.

Para `oom` y `crashloop`, la mutación de memoria o env y las dos anotaciones
neutras de `spec.template.metadata.annotations` se envían **en el mismo patch
strategic merge**. El cambio de estrategia sigue siendo una operación previa,
que no cambia la plantilla. Se actúa sobre el contenedor `server` de los tres
snapshots base, preservando los demás campos y contenedores:

* `execution.local/attempt`: contador por caso, empezando por `1`. Kubernetes
  exige valores de anotación de tipo string, por lo que el entero se representa
  en decimal (`"1"`, `"2"`, …).
* `execution.local/case`: ID neutro del caso. Es necesario porque dos casos
  diferentes comienzan ambos por `1`; sin esta segunda clave, sus plantillas
  podrían volver a ser idénticas.

`state.py` guarda `case_attempts` antes de la primera mutación del intento.
Al reanudar el mismo caso se reserva el siguiente entero; otro caso conserva
su propio contador. Un intento cuyo patch falla también consume el número
reservado. Los estados anteriores sin `case_attempts` se cargan como `{}`.
No hay contador global ni cambios en las recetas `cpu` y `memory`.

La restauración automática, incluida la de `finally`, elimina ambas claves con
valores `null` en el patch que repone memoria/env. `restore` manual también las
quita en los tres Deployments y verifica su ausencia, conservando anotaciones
ajenas. Los comandos de recuperación impresos incluyen esa limpieza. Los
snapshots base no contienen estas dos claves; están reservadas para el ejecutor.

### Comando exacto del piloto

Se eligió **`--plan-spec`**, con el archivo incorporado
`campana/plan_retry_spec.json`: dos `oom` de `currencyservice` consecutivos,
misma receta y parámetros (límite de memoria por defecto: `24Mi`). Solo difieren
los IDs y sus metadatos neutros de ejecución. Desde esta raíz, usando las
variables PowerShell de la sección de preparación y rutas de piloto nuevas:

```powershell
python -B -m ejecutor plan --seed 42 --dev-run --plan-spec .\campana\plan_retry_spec.json --plan-out "$private\plan_retry.json"
python -B -m ejecutor run @common @pilotPaths @signal --plan "$private\plan_retry.json" --dev-run --confirm-real
```

El segundo comando es para la validación operativa posterior por el usuario.
Aquí se ejecutó su camino CLI exclusivamente con dobles, endpoints HTTP en
loopback y esperas reducidas a cero en los parámetros de prueba. La prueba es
`test_retry_plan_two_identical_oom_cases_end_to_end` en `tests/test_v1_cli.py`.

### Custodia y alcance de la verificación

Según la **verificación del orquestador proporcionada en la tarea**, no una
lectura realizada en esta sesión: `rca_exporter/k8s.py`, `summarize_pods`,
proyecta campos explícitos sin `metadata.annotations`;
`rca_exporter/exporter.py`, líneas aproximadamente 166–378, construye
`k8s_state.json` sin anotaciones de Deployment/ReplicaSet/pod. La conclusión
aportada por esa fuente es que las anotaciones no se filtran a la salida del
exportador. No se accedió al código externo ni se ejecutó el exportador real.
El comportamiento real del controlador de Kubernetes con estas anotaciones
queda pendiente de validación con clúster.

Las pruebas nuevas de `tests/test_retry.py` cubren el contador persistente,
reanudación de ambas recetas, reutilización con anotaciones retiradas solo en
el doble, neutralidad léxica y reserva previa a la mutación. Las pruebas CLI
cubren el piloto y la limpieza manual conservando anotaciones ajenas.
Las dos pruebas inversas de `tests/test_recipes.py` se adaptaron al patch
atómico en lugar de `kubectl set`. La prueba de preflight saludable acepta
exclusivamente el FAIL de la guarda OneDrive cuando su temporal está dentro
de OneDrive, y sigue verificando que todas las operaciones sean de lectura.

Resultado histórico ejecutado en 0.3.0: **113 pruebas, todas OK**, en 77.438 s,
con Python 3.14.9. Se conservan las 106 pruebas previas (con las tres
adaptaciones indicadas) y se añaden siete. No se ejecutó la suite con un
intérprete 3.9; el código de ejecución mantiene biblioteca estándar y
anotaciones pospuestas, sin incorporar APIs posteriores a 3.9.

Para ejecutar toda la suite dejando también los temporales de los subprocesos
dentro de esta raíz (sin depender del directorio temporal externo del sistema):

```powershell
python -B -c "import os,tempfile,unittest; tempfile.tempdir=os.getcwd(); os.environ['TMPDIR']=os.getcwd(); os.environ['TEMP']=os.getcwd(); os.environ['TMP']=os.getcwd(); r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('tests',top_level_dir='.')); raise SystemExit(not r.wasSuccessful())"
```

Algunas pruebas heredadas usan `mkdtemp` sin limpieza: con este comando sus
directorios `ejecutor_test_*`, `exp_test_*` y `state_test_*` quedan en esta raíz.
