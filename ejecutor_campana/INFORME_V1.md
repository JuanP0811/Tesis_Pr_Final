# Cierre v1 — ejecutor_campana 0.2.0

Fecha: 2026-11-08. Todo el trabajo persistente quedó bajo esta raíz.
Se respetaron las exclusiones `evaluador/`, `agentes/`, `rca_blind_runs/` y `.env`.
No se usó clúster ni red externa. `--confirm-real` solo se ejecutó en las
pruebas con kubectl y exportador falsos. Los temporales de pruebas se borran.

## A1–A8: resultado verificado

**HECHO significa implementado y ejecutado con dobles en esta sesión. No
significa verificado contra un clúster real.**

| Requisito | Estado | Evidencia ejecutada |
|---|---|---|
| A1. Camino real CLI → Campaign | HECHO | CLI como subproceso con `--confirm-real`: cuatro tipos, restauración de cada caso, parada por restauración fallida, `restore`, piloto y reanudación. SubprocessExecutor y RealSubprocessRunner ejecutaron scripts falsos; contexto/namespace fijos. Gate sin confirmación conservado. |
| A2. Prometheus HTTP | HECHO | Servidor HTTP loopback; memoria actual de currencyservice provoca un restart a 78 MiB, consultas Jaeger, backend caído y series vacías. NaN y límite ausente rechazados unitariamente. Timeout/reintento implementados con urllib; el escenario HTTP 503 recorre ambos intentos. |
| A3. Preflight solo lectura | HECHO | PASS con dobles sanos, sin escribir estado/verdad ni dejar temporales; FAIL independiente con contexto erróneo, Deployment alterado, pod no Ready, backend HTTP caído, StressChaos residual, OneDrive y timestamp RS inválido. Prueba adicional de rechazo de siete operaciones mutantes en la puerta de solo lectura. No se carga ningún plan. |
| A4. Guarda propia Jaeger | HECHO | CLI con memoria alta seguida de recuperación; agotamiento conserva estado y permite reanudar. FakeClock verifica intervalos 15/15 s y límite 31 s mediante último intervalo de 1 s. Se audita cada proporción en `<registro-privado>.ejecucion.log` y la final en la verdad del caso. Default 0.7: discrepancia de fuente explicada abajo. |
| A5. Higiene con espera | HECHO | CLI con pods/StressChaos que se limpian durante la espera y con pods que nunca se limpian. FakeClock verifica recuperación a 30 s y timeout residual a 16 s. Tiempo transcurrido guardado en logs privados y verdad del caso que se inyecta. |
| A6. Asentamiento desde Ready | HECHO | CLI con Ready antiguo y settle de 600 s no espera; FakeClock usa la última transición entre cuatro pods y espera solo 90 de los 120 s. Timestamp ausente se rechaza en modo real. |
| A7. Logs privado/público | HECHO | CLI de cuatro tipos verifica archivo privado con duración/tipo/servicio/mediciones/códigos y barre el público contra tipos, servicios y variable. Cada registro público tiene exactamente `case_id`, `fase`, `ts_utc`. |
| A8. Piloto y custodia de verdad | HECHO | CLI `--dev-run --limit 2` escribe dos registros en la ruta privada indicada; se comprueba unicidad de `truth.jsonl` en el árbol temporal y contenido exacto de la carpeta de casos. Reanudación completa los otros dos IDs sin repetir los primeros. |

## Pruebas ejecutadas

Antes de editar:

```text
python -B -m unittest discover -s tests
Ran 73 tests in 0.316s
OK
```

Última ejecución completa después de todos los cambios de código:

```text
python -B -m unittest discover -s tests -t . -v
----------------------------------------------------------------------
Ran 106 tests in 59.126s

OK
```

**106 aprobadas; 0 fallas; 0 errores. 73 heredadas + 33 nuevas. Ninguna prueba
heredada fue modificada ni eliminada.** No se añadió dependencia de terceros.

Durante el desarrollo hubo una falla en una prueba nueva: comparaba la lista
de variables env por orden después de restaurar; `kubectl set env` puede
reordenarla. Se corrigió esa prueba nueva para comparar semánticamente contra
`BaselineState.diff`, sin relajar los valores exigidos. La suite final anterior
incluye la corrección y las verificaciones adicionales posteriores.

### Nuevas pruebas

* `tests/test_v1_cli.py`: **20 pruebas** de CLI como subproceso. Usa
  `tests/fake_kubectl.py`, copiado a una carpeta temporal y pasado con
  `--kubectl`; persiste un JSON de Kubernetes y registra todas las órdenes.
  `tests/fake_exporter.py` se copia como módulo `rca_exporter.py` y registra
  argv/cwd, creando manifests. Un servidor HTTP en `127.0.0.1` simula los
  endpoints y las consultas vectoriales de Prometheus. Incluye cuatro tipos,
  restauración fallida, restore, piloto/resume, siete fallas de preflight,
  memoria currencyservice, guardas/higiene, datos ausentes y settle ya cumplido.
* `tests/test_v1_guards.py`: **13 pruebas**. Sondeo cada 15 s y último intervalo
  recortado, agotamientos, recuperación, último Ready, timestamp ausente,
  puerta de solo lectura, error no cero, NaN, límite ausente, RFC3339,
  visibilidad tardía/precisión de segundos del RS y reutilización de RS anterior.

Los intervalos largos se prueban con FakeClock. Las pruebas CLI de espera
usan presupuestos de un segundo con reloj real y backends falsos.

## Archivos exactos

Rutas relativas a
`C:\Users\JPbau\OneDrive\Documents\Ultimo Semestre\Tesis\ejecutor_campana\`.

### Creados

```text
ejecutor/executionlog.py
ejecutor/monitoring.py
ejecutor/preflight.py
ejecutor/runtime.py
tests/fake_exporter.py
tests/fake_kubectl.py
tests/test_v1_cli.py
tests/test_v1_guards.py
INFORME_V1.md
```

### Modificados

```text
ejecutor/__init__.py
ejecutor/cli.py
ejecutor/exporter.py
ejecutor/kubeclient.py
ejecutor/runner.py
README.md
CHANGELOG.md
INFORME_FINAL.md
```

`INFORME_FINAL.md` se conserva como informe histórico de v0 y ahora enlaza
este cierre. `_test_run_output.txt` también sigue siendo el registro histórico
de v0, no la salida de las 106 pruebas. Los snapshots/plantillas y las 73
pruebas originales permanecen intactos.

## Decisiones y alcance pendiente

1. **Sin validación real.** No se ejecutaron preflight, piloto, exportador,
   mutaciones ni restauración contra Docker Desktop o Chaos Mesh reales.
   Tampoco se comprobó la calidad/completitud de métricas, logs o trazas de
   evidencia real. El procedimiento exacto para el operador está en README.
2. **Fuente del default Jaeger.** Se leyó `_inputs/exportador_help.txt`:
   documenta el parámetro y el rango, pero no su valor por defecto. Se usa
   **0.7**, documentado en la tabla de `_inputs/exportador_README.md`, y se pasa
   explícitamente al exportador. No fue posible extraer un número que no
   figura en la ayuda; no se modificaron los insumos para aparentarlo.
3. **Series Prometheus asumidas.** Currencyservice usa
   `container_memory_working_set_bytes` de contenedores no vacíos/no POD en
   `online-boutique`, máximo en MiB. Jaeger usa suma por namespace/pod de
   working set frente a suma de `kube_pod_container_resource_limits` con
   `resource="memory", unit="byte"`, y máximo de las proporciones de pods
   `jaeger.*`. Deben existir esas métricas/etiquetas en la instalación real.
   Ausencia, formato inválido o límite no positivo fallan explícitamente.
   No se calibró el umbral ni se verificó compatibilidad con métricas antiguas.
4. **ReplicaSets reutilizados.** Se espera hasta 120 s por una identidad nueva
   y se contempla la precisión de segundos de creationTimestamp. Si Kubernetes
   reutiliza un ReplicaSet viejo al repetir una plantilla, el programa no usa
   su fecha antigua como nueva inyección: diagnostica y restaura. Esto puede
   impedir completar casos repetidos en un clúster que conserve ese RS.
   La prueba con doble cubre el diagnóstico; la conducta del controlador real
   sigue sin verificar. No se añadió borrado de RS ni una fuente alternativa
   aproximada de `t_inject` para eludir este límite.
5. **Restauración y allowlist.** Repara las mutaciones propias: memoria, env,
   estrategia y StressChaos `inj-*`. Un CPU alterado por otra causa se detecta
   pero no se corrige ampliando la allowlist. Otros StressChaos no se borran;
   preflight los diagnostica. Un corte forzoso del proceso o del equipo no puede
   garantizar el `finally`; quedan restauración asistida y logs privados.
6. **Reanudación y exportaciones.** El estado no tiene hash del plan; debe
   reutilizarse el plan original y los mismos parámetros/rutas. No hay bloqueo
   para dos campañas concurrentes. Una exportación fallida se marca completada
   sin reintento automático, como en v0, y la CLI sale con 1. Una salida parcial
   de un caso interrumpido debe conservarse aparte antes de reintentar: no se
   fuerza `--overwrite`. No se ensayó una campaña de horas ni cortes de energía.
7. **Presupuesto temporal.** Se usa tiempo transcurrido del reloj, incluyendo
   las consultas, con intervalos de hasta 15 s. Una operación bloqueada ya
   lanzada puede añadir su timeout al presupuesto; HTTP tiene dos intentos de
   5 s por defecto, kubectl timeout de proceso 180 s y exportador 1800 s.
   No hay cancelación asíncrona de una consulta cuando vence el presupuesto.
8. **Compatibilidad Python.** Se usa biblioteca estándar y anotaciones
   diferidas donde corresponde. Las pruebas se ejecutaron con el `python`
   disponible en este entorno; no se ejecutó una matriz de intérpretes ni una
   instalación específica de Python 3.9. El modo inyectado heredado admite
   fixtures sin timestamp Ready; el camino real lo exige y diagnostica su
   ausencia.
9. **Alcance del anonimato.** La proyección pública del log se verifica por
   barrido; el exportador falso no demuestra que el exportador real o sus
   manifests cumplan cualquier contrato adicional de anonimato. Preflight
   imprime nombres de Deployments para diagnosticar la base, sin abrir planes.
   Se conserva la salida de comandos manuales del operador ante restauración
   fallida, que puede mencionar servicio/variable; no se copia al log público.
10. **Preflight es diagnóstico.** Comprueba el contexto actual y pide todas
    las lecturas namespaced explícitamente en `online-boutique`; no cambia el
    namespace por defecto del kubeconfig. `estado` sigue mostrando snapshots,
    sin comparación viva. Preflight no es una simulación de una campaña ni
    garantiza que no cambie el clúster después de sus comprobaciones.
