# CHANGELOG

## 0.4.1 (2026-12-03)

* run --confirm-real valida --signal-baseline antes de crear dependencias del
  clúster: cobertura por servicio/métrica y muestras válidas, con error explícito.
* (c) conserva CPU de currencyservice pero excluye su memoria; CPU/mem de los
  demás servicios y la regla de higiene (>90 min / >77 MiB) se conservan.
* El Ready posterior al rollout de higiene se persiste en hygiene_restarts,
  alimenta la separación global PRE+MARGEN tras resume y se registra en el log
  privado. La evidencia a_temporal usa el enganche existente sin modificar cleanliness.py.
* Pruebas y resultados ejecutados: INFORME_fase3_senal_higiene.md.

## 0.4.0 (2026-12-02)

* NetworkChaos delay/loss: recetas, allowlist inj-*, timestamps, restauración,
  higiene, planes explícitos y CLI, con dobles de kubectl.
* Separación global PRE+MARGEN desde restauración confirmada; piso Ready y
  cooldown por mismo servicio. Historial de todos los intentos y recuperación
  de estados antiguos desde verdad privada; error cerrado ante tiempos ausentes.
* Guarda CPU/mem inyectable con línea base explícita, tres lecturas dentro de banda
  y timeout que marca dudoso/SignalNotSteady. p95/error_rate quedan en exportador.
* Higiene de anotaciones ajenas y segunda comprobación tras las esperas.
  Descubrimiento de todos los otros CRD *Chaos y bloqueo ante residuales,
  incluidas pruebas de PodChaos a nivel de biblioteca y CLI.
* Contrato --other-intervals y --require-clean-window; código 4, contaminación
  temporal/clúster: tres intentos máximo y exclusión con continuación del plan.
* limpieza.json privado v2 y scripts/verificar_limpieza.py independiente, informes
  JSON/Markdown, comparación de discrepancias y salida no cero ante datos insuficientes.
* Versión inicial verificada: 131 pruebas OK (86.812 s). Suite final completa:
  159 pruebas OK (162.456 s), 28 pruebas nuevas. Cambios de fixtures/expectativas
  heredadas detallados en INFORME_fase2_ejecutor.md.

## 0.3.2 (2026-11-08)

* OOM fija requests.memory y limits.memory al mismo valor de inyección (24Mi
  por defecto) en un único patch de plantilla con las anotaciones de intento.
* Restauración automática, asistida por CLI y recuperación impresa reponen
  ambos valores desde el snapshot capturado. La automática repone estrategia
  aun si falla la restauración de memoria; cubierto también el fallo de inyección
  posterior al cambio a Recreate.
* Baseline captura/compara requests_memory; preflight y verificación posterior
  a restore heredan esa comparación. Estado muestra también requests.memory.
* Doble kubectl valida requests <= limits sobre el resultado fusionado del
  patch, con cantidades de memoria comparables y rechazo sin persistencia.
* Nueve pruebas nuevas; las 122 heredadas mantienen sus cuerpos intactos.
  Secuencia rojo/verde ejecutada sobre la misma prueba antes/después del fix,
  reproduciendo literalmente el rechazo reportado por el usuario.
* Verificación exclusivamente local con dobles; el piloto real queda pendiente
  de confirmación por el usuario. Detalles en INFORME_OOM_REQUESTS.md.
* Suite completa ejecutada: **131 pruebas, OK, 115.361 s**; las 122 pruebas
  iniciales también se ejecutaron antes del cambio: OK, 104.181 s.

## 0.3.1 (2026-11-08)

* Se elimina exclusivamente `container!="",container!="POD"` de las consultas
  de memoria de currencyservice y Jaeger, según
  `campana/parametros-campana.json`, `memoria_prometheus.nota_metrica`.
  Currencyservice conserva namespace/pod, max y MiB; Jaeger conserva
  `sum by (namespace,pod)` en cualquier namespace. La consulta de límites
  de kube-state-metrics queda literalmente intacta.
* Preflight fallido añade el recuento de series crudas de la misma métrica
  solo con selector de pod y, si es cero, sin selectores. Incluye consultas
  literales, distingue cero de diagnóstico no disponible y conserva el error
  original. Sin peticiones adicionales en el camino exitoso ni en `run`.
* Se rechazan respuestas ambiguas para currencyservice y claves duplicadas
  namespace/pod de Jaeger, sin confundir pods homónimos en namespaces distintos.
* Nueve pruebas nuevas con el servidor HTTP local existente: compatibilidad
  con/sin container, valores y separación de namespaces, límites originales,
  diagnóstico de las tres consultas, ausencia total, ambigüedad, fallo del
  diagnóstico y ausencia de diagnóstico fuera de preflight. Las 113 pruebas
  heredadas no se modifican; su fixture HTTP admite respuestas configurables.
* Suite completa ejecutada: **122 pruebas, OK**, Python 3.14.9, 107.849 s
  (113 heredadas y nueve nuevas). Solo dobles y HTTP loopback, con temporales
  dentro de esta raíz. Sin validación contra el clúster real ni Python 3.9.

## 0.3.0 (2026-11-08)

* `oom`/`crashloop`: memoria/env y anotaciones neutras `execution.local/attempt`
  y `execution.local/case` en el mismo patch strategic merge, sobre `server`.
  La segunda clave distingue casos diferentes con contador inicial 1.
* Contador `case_attempts` persistido por caso antes de mutar, compatible con
  estados anteriores y reanudación. Sin cambios a recetas cpu/memory.
* Restauración automática/manual elimina ambas claves y conserva anotaciones
  ajenas; comprobación de ausencia y comandos de recuperación actualizados.
* Piloto incorporado `campana/plan_retry_spec.json`, utilizable con `--plan-spec`:
  dos oom idénticos y consecutivos de currencyservice.
* Doble kubectl conserva el historial por plantilla y reutiliza nombre/UID/fecha
  al repetirla. Pruebas de aborto sin anotaciones, reanudación con ellas,
  contador, neutralidad léxica, restauración y piloto CLI completo.
* Se adaptan dos pruebas de recetas al patch atómico y una de preflight a
  temporales locales en OneDrive; se conserva intacta la prueba de diagnóstico
  `test_reused_replicaset_is_diagnosed_instead_of_old_timestamp` de v1.
* Verificación del exportador citada como información del orquestador, sin
  lectura externa propia. Sin validación contra Kubernetes real.
* Suite completa ejecutada: **113 pruebas, OK**, Python 3.14.9, 77.438 s
  (106 pruebas previas conservadas, tres adaptadas, y siete pruebas nuevas).
  No se ejecutó en un intérprete Python 3.9.

## 0.2.0 (v1, 2026-11-08)

* Cableado CLI → Campaign con kubectl configurable, contexto/namespace fijos,
  reloj real, exportador por subproceso en su cwd explícito y persistencia.
* `preflight` independiente del plan, PASS/FAIL por comprobación, puerta
  adicional de solo lectura, temporales borrados y aviso FAIL de OneDrive.
* HTTP urllib con timeout y reintento; memoria de currencyservice y guarda
  propia de Jaeger, sin valores por defecto cuando faltan métricas.
* Esperas de higiene y Jaeger acotadas con sondeo de 15 s; asentamiento desde
  el último Ready. Registro privado de mediciones y tiempos esperados.
* Logs de ejecución privado y público; el público proyecta solo ID/fase/UTC.
* Códigos no cero de kubectl dejan de ignorarse; se compara la restauración
  con los snapshots y se registra la verdad también ante excepciones.
* Observación acotada de ReplicaSets nuevos, excluyendo identidades previas
  y contemplando la precisión de segundos de creationTimestamp.
* Piloto y reanudación por CLI probados con subprocesos falsos y HTTP local.
  Las 73 pruebas heredadas se conservan sin cambios.
* Documentación del procedimiento operativo y de límites no verificados
  contra un clúster real en INFORME_V1.md.

## 0.1.0 (build inicial, solo simulado)

* Primera versión del ejecutor de campaña.
* Subcomandos `plan`, `run`, `restore`, `estado`.
* Parser YAML mínimo propio (`ejecutor/yamlmini.py`) para leer los 3
  Deployments congelados sin dependencias externas.
* Allowlist estricta de `kubectl` (`ejecutor/kubeclient.py`).
* Recetas `cpu`, `memory`, `oom`, `crashloop` con restauración inversa
  explícita (`ejecutor/recipes.py`).
* Cálculo de `t_inject` desde ReplicaSet (oom/crashloop) o StressChaos
  (cpu/memory) (`ejecutor/tinject.py`) — forma de la respuesta de kubectl
  NO verificada contra clúster real.
* Higiene entre casos: pods Ready, sin StressChaos residual, regla de edad
  /memoria de currencyservice, asentamiento (`ejecutor/hygiene.py`).
* Detección de contaminación por reinicios ajenos/propios, pods no Ready,
  restauración pendiente (`ejecutor/contamination.py`).
* Cliente del exportador congelado vía subproceso, con verificación de
  código de salida 0 + existencia de `manifest.json`
  (`ejecutor/exporter.py`).
* Orquestador de campaña (`ejecutor/runner.py`): higiene → asentamiento →
  inyectar → esperar POST+delay → exportar → restaurar (en `finally`) →
  comprobar → siguiente caso. `other-injections` crece caso a caso.
  Fallos de restauración detienen la campaña.
* Estado persistente para `--resume` (`ejecutor/state.py`).
* Generación de plan con semilla reproducible y asignación de variable de
  `crashloop` también determinista (`ejecutor/plan.py`).
* Saneado de consola para no filtrar tipo/servicio (`ejecutor/console.py`).
* 73 pruebas unitarias/integración con dobles de `kubectl` y del
  exportador; sin red, sin cluster.
* Sin verificación contra un clúster `docker-desktop` real (no disponible
  en este entorno de desarrollo).
