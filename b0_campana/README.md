# rca_k8s — reglas K1–K5 para B0+K8s

Paquete autónomo, biblioteca estándar de Python **≥3.12**, versión `1.0.0`;
perfil congelado `K8S-RULES-1.0.0`. Sin instalación de dependencias.

## Procedimiento exacto

Desde la raíz `b0_campana/`:

```sh
python -B -m rca_k8s evaluate --case-dir DIR --out FILE
```

`DIR` debe contener `metrics.json` y `k8s_state.json`. Solo se leen esos dos
archivos. `FILE` no debe existir y su carpeta padre debe existir. La creación
es exclusiva: si ya existe, devuelve código **2** sin modificarlo. Los errores
de entrada/salida también devuelven 2; éxito devuelve 0. No se crean carpetas.
No se necesita red, clúster, kubectl ni reloj. La CLI ofrece únicamente el
subcomando `evaluate` y los argumentos indicados (además de la ayuda estándar).

En esta tarea, todos los datos ejecutados son fixtures sintéticos y todos los
temporales se crean dentro de esta raíz. No se ejecutó contra datos reales.

## Entrada

- `metrics.json`: objeto con `window` (`start`, `t_inject`, `end` en ISO-8601 UTC)
  y `services` (mapa servicio → objeto). Se conservan los campos extra de `window`.
- Por servicio: `over_time.NOMBRE.PRE/POST/WINDOW` contiene listas de
  `{labels: {...}, value: número finito}`. Labels usados: `pod`, `container`, `reason`.
  Se consultan `restarts_increase`, `terminated_reason_max`,
  `last_terminated_reason`, `last_terminated_exitcode`, `waiting_reason_max`.
  Para distinguir falta total de datos en K2/K3 se comprueba únicamente si hay
  alguna entrada POST en cualquier serie `over_time`; sus otros valores no puntúan.
- `series.container_ready`: lista por pod de `{labels, points: [[epoch, valor], ...]}`.
- `k8s_state.json`: objeto con `events_grouped`, lista de eventos con `service`,
  `object_kind`, `reason`, `types`, `count`, `first_phase`. No se usan snapshots,
  nombres de objeto, mensajes ni otros archivos del caso.

PRE = `[start, t_inject)`; POST = `[t_inject, end]`. No se rellenan muestras.
Los timestamps de readiness fuera de la ventana se descartan.

`load_case()` devuelve `metrics`, `k8s_state`, `window_epoch` e `inputs_sha256`.
Valida las estructuras consumidas y lanza `CaseFormatError` con atributo `code`:
`MISSING_WINDOW`, `MISSING_SERVICES`, `MISSING_EVENTS_GROUPED`, `INVALID_WINDOW`,
`INVALID_SERVICES`, `INVALID_SERVICE`, `INVALID_OVER_TIME`, `INVALID_LABELS`,
`INVALID_SERIES`, `INVALID_READY_SERIES`, `INVALID_READY_POINT`,
`INVALID_EVENTS_GROUPED`, `INVALID_EVENT`, `INVALID_ROOT`, `INVALID_JSON`,
`INPUT_READ_ERROR`. No infiere timestamps locales ni convierte ausencia en salud.

## Reglas y alcance

| Regla | Evidencia nueva POST | Tratamiento de PRE / ausencia |
|---|---|---|
| K1 RESTART | Suma positiva de reinicios POST sin reinicios PRE | Reinicios PRE → no evaluable; POST vacío → no evaluable |
| K2 TERMINATED | Tupla nueva `(pod, container, reason)` permitida en cualquiera de las dos series | Unión de ambas series PRE evita estado heredado; sin registro → no disparada, salvo ausencia total de `over_time.POST` |
| K3 WAITING | Tupla nueva de razón de espera permitida | No considera arranque normal; misma excepción de ausencia total que K2 |
| K4 READY | Al menos 3 timestamps POST con máximo entre pods igual a 0, ninguno PRE | Un pod listo en esa marca evita falsos positivos por reemplazo; sin POST → no evaluable |
| K5 EVENTS | Pod, Warning, razón permitida, primera ocurrencia POST | Solo corroboración; ignora Normal, otros kinds y eventos previos |

Todas las listas de razones, la lista blanca de kinds y el umbral configurable
están en el único `RULES_PROFILE` de `rca_k8s/rules.py`. El hash es SHA-256 del
JSON UTF-8 con claves ordenadas, separadores `(',', ':')` y sin escape ASCII.
Cambiar una constante cambia el hash; este perfil debe permanecer congelado
para comparar ejecuciones de esta versión.

K1 suma solo valores positivos. Por su contrato, PRE ausente tiene suma vacía
0; se exige POST no vacío para evaluarlo. K4 también usa el recuento observado
de PRE, sin exigir muestras PRE. Esto no constituye una declaración de salud.

K2/K3 muestran las tuplas permitidas observadas en POST, tanto nuevas como
heredadas, ordenadas y deduplicadas. K2 añade el exit code del mismo pod/container
en POST o `null`. Si hay múltiples códigos para esa identidad, se toma su máximo
como desempate determinista; nunca decide el disparo. Un 137 solo no puntúa.
K5 agrega conteos enteros no negativos por razón; registros con conteo inválido
se ignoran. Eventos que incluyen `Normal` se ignoran incluso si incluyen Warning.

**No cubre CPU, latencia ni red**. No atribuye mecanismos ni culpables, no
clasifica casos y no integra el ranking B0. Los reemplazos de pod y los eventos
de campaña no son por sí solos evidencia. Los objetos fuera de la lista blanca
no se copian a ninguna salida; en particular se excluyen objetos Chaos.
**Ausencia de evidencia no es salud.** Las reglas describen lo observado, no el
mecanismo. `k8s_state.pods` es un snapshot y no se usa.

## Salida y API

JSON UTF-8 con `sort_keys=True`, `indent=2`, `ensure_ascii=False`,
`allow_nan=False` y salto LF final. Bytes idénticos para la misma entrada:

- `rules_version`, `profile_sha256`.
- `window`: copia completa del objeto de entrada.
- `inputs_sha256`: SHA-256 de los bytes originales, claves `metrics.json` y `k8s_state.json`.
- `services`: orden alfabético; cada servicio contiene K1–K5 con `status`,
  `reason_codes` y `evidence`, además de `f_flag`, `f_status`, `corroborated_by_events`.
- `caveats`: lista fija de las tres limitaciones anteriores.

Evidencia: K1 `{restarts_pre, restarts_post, pods}` (`restarts_post=null` si falta);
K2 `{terminations: [{pod, container, reason, exit_code}]}`;
K3 `{waiting: [{pod, container, reason}]}`;
K4 `{unready_pre, unready_post, samples_pre, samples_post}`;
K5 `{events: [{reason, count}]}`.

`f_flag=1` si alguna K1–K4 dispara; K5 nunca lo cambia.
`f_status`: `evidence` si alguna dispara, `not_assessable` si todas K1–K4 son
no evaluables y `no_evidence` en los demás casos. No aplica peso 3 ni tope B0.

```python
from rca_k8s import evaluate_case, f_flags

result = evaluate_case("DIR")
flags = f_flags(result)  # función pura: {servicio: 0 | 1}
```

## Pruebas

Comando oficial (solo fixtures sintéticos; temporales dentro de esta carpeta):

```sh
python -B -m unittest discover -s tests -t . -v
```

Incluye semántica K1–K5, límites temporales, reemplazos, herencia, agregación,
ruido, fuga, determinismo, hashes, formato, CLI real y verificación A6 por AST.
El paquete no importa `socket`, `urllib`, `http` ni `subprocess`. Solo las pruebas
usan `subprocess` para ejecutar la CLI con el intérprete local y fixtures propios.
El recuento ejecutado se documenta en `INFORME_reglas_k8s.md`.
