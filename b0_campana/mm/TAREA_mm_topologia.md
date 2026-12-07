# TAREA integración de desempate por topología en b0_mm (único B0)

Trabajo SOLO en "mm/" (tu directorio de trabajo actual es su raíz). No leas ni escribas en carpetas
hermanas (`dtf/`, `core/`, `diagnose/`, `combine/`, `convert/`, `drive/`, `pipeline/`, `rca_k8s/`, `tests/` de
otros paquetes). No hay red, no hay clúster, no hay clave de ningún proveedor: todas las pruebas usan
datos sintéticos (tablas parquet construidas en memoria con pyarrow, documentos JSON de ejemplo), nunca
datos reales ni la carpeta `tests/fixtures_dev/` de otro caso que no hayas creado tú mismo si lo necesitas.
Tu entorno de ejecución rechaza automáticamente cualquier acceso a rutas fuera de tu directorio de trabajo
— no lo intentes, ni siquiera de solo lectura. Las 36 pruebas actuales de `mm/tests/` deben seguir pasando;
si alguna debe cambiar de comportamiento esperado por este cambio, dilo explícitamente y por qué.

## Contexto (evidencia ya confirmada por el orquestador, cópiala tal cual, no la re-derives)

`b0_mm` es el único baseline B0 oficial. Hoy sus componentes `T` y `D` (en `b0_mm/components.py`,
función `compute_components`) dependen SOLO de trazas (Jaeger): `T` viene de `t["T"]` (ya calculado en
`traces.py`, persistencia de latencia propia); `D` exige que haya un hallazgo de degradación de trazas en
un edge de un llamador. Cuando no hay trazas útiles (la mayoría de los fallos de `cpu`/`memory`/`oom`/
`crashloop`), `T` y `D` casi siempre quedan en 0, lo que produce muchos empates en la banda superior
(`TOP_BAND_TIE`). En la corrida real de los 29 casos: 14 diagnosticados, 15 abstenidos (11 por empate,
4 sin candidato).

Existe una variante hermana ya construida y ya evaluada, `b0_dtf` (actualmente fuera del B0 único, por
decisión de diseño previa — el investigador autorizó revertir esa decisión), que calcula `T` y `D`
SIN trazas, usando solo métricas + topología declarada. En la misma corrida de 29 casos, sobre el
subconjunto de 17 casos de recursos/contenedor, `b0_dtf` acertó servicio+tipo en 11 casos frente a los
6 de `b0_mm` actual — una mejora real y ya medida, no solo teórica.

El mecanismo EXACTO de `b0_dtf` (cópialo literal, no lo reinterpretes ni lo "mejores"):

```python
# onset.py (idéntico, cambia solo DTF_PROFILE -> MM_PROFILE como fuente de constantes)
from fractions import Fraction
import math


def median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def signal_onset(times, values, temporal_policy, direction, rules):
    if direction not in ("increase", "decrease"):
        return None
    reference, analysis = temporal_policy["reference"], temporal_policy["analysis"]
    samples = sorted((int(t), Fraction(x)) for t, x in zip(times, values)
                     if x is not None and math.isfinite(x))
    pre = [x for t, x in samples if reference["start"] <= t < reference["end"]]
    if len(pre) < rules["min_pre_samples"]:
        return None
    m0 = median(pre)
    mad0 = median([abs(x - m0) for x in pre])
    effect = rules["zero_mad_min_effect"]
    threshold = Fraction(effect["numerator"], effect["denominator"])
    streak = []
    for t, x in samples:
        if not analysis["start"] <= t < analysis["end"]:
            continue
        diff = x - m0 if direction == "increase" else m0 - x
        if mad0 > 0:
            deviates = diff > rules["mad_multiplier"] * mad0
        else:
            denominator = abs(x) + abs(m0)
            deviates = diff > 0 and denominator != 0 and diff / denominator >= threshold
        if deviates:
            streak.append(t)
            if len(streak) == rules["consecutive_samples"]:
                return streak[0]
        else:
            streak.clear()
    return None


def finding_directions(service, ranking_decision, findings_doc, signals):
    """Une exclusivamente finding_refs locales elegibles, nunca derived_refs."""
    links = {}
    entities = ranking_decision["frozen_contract_view"]["analytical"]["complete_observed_entities"]
    for entity in entities:
        if not entity.get("eligible") or entity["candidate_service"]["raw_names"][0] != service:
            continue
        for observation in entity.get("local_observations", []):
            for ref in observation.get("finding_refs", []):
                links.setdefault(ref, set()).update(observation.get("signals", []))
    directions = {signal: set() for signal in signals}
    for finding in findings_doc["frozen_contract_view"]["findings"]:
        direction = finding.get("derived_values", {}).get("direction")
        if (finding.get("entity") != service or finding.get("status") != "triggered"
                or direction not in ("increase", "decrease")):
            continue
        for signal in links.get(finding["finding_id"], set()):
            if signal in directions:
                directions[signal].add(direction)
    return directions


def service_onset(service, table, temporal_policy, ranking_decision, findings_doc, onset_rules):
    times = table["time"].to_pylist()
    found = []
    directions_by_signal = finding_directions(service, ranking_decision, findings_doc, onset_rules["signals"])
    for signal, directions in directions_by_signal.items():
        column = service + "_" + signal
        if column not in table.column_names:
            continue
        for direction in sorted(directions):
            value = signal_onset(times, table[column].to_pylist(), temporal_policy, direction, onset_rules)
            if value is not None:
                found.append(value)
    return min(found) if found else None
```

```python
# fragmento de b0_dtf/components.py: regla exacta de T y D topológicos (misma forma, no reinventar)
def topology_components(local_evidence_by_service, onsets, topology):
    """local_evidence_by_service: {service: bool} (True si A>0 o F==1, SIN mirar trazas).
    Devuelve {service: {"T_topology": 0|1, "D_topology": 0|1}}."""
    result = {}
    for service, has_evidence in local_evidence_by_service.items():
        onset = onsets.get(service)
        callers = [c for c in topology.callers(service) if local_evidence_by_service.get(c, False)]
        comparable = [c for c in callers if onsets.get(c) is not None]
        t = int(bool(has_evidence and onset is not None and comparable
                      and all(onset < onsets[c] for c in comparable)))
        d = int(bool(has_evidence and callers))
        result[service] = {"T_topology": t, "D_topology": d}
    return result
```

Los pesos y topes de `b0_dtf` (`DTF_PROFILE`) son IDÉNTICOS a los de `b0_mm` (`MM_PROFILE`):
`weights = {"A": 10, "F": 3, "T": 2, "D": 1}`, `caps = {"F": 1, "T": 1, "D": 1}`. La topología declarada
es la MISMA (mismo archivo `topology/topologia.txt`, ya presente en `mm/`, ya cargado por
`mm/b0_mm/topology.py::load_topology`). El bloque de constantes de "onset" a copiar literal en
`MM_PROFILE` es:
```python
"onset": {
    "signals": ["cpu", "mem"], "mad_multiplier": 3,
    "consecutive_samples": 2, "min_pre_samples": 3,
    "zero_mad_min_effect": {"numerator": 1, "denominator": 5},
},
```

Las entradas de `run_dir` que ya existen (en el pipeline real, fuera de tu alcance, NO las toques ni las
leas) para cada caso son: `run_dir/convert/inputs/<case_id>/<case_id>_metrics.parquet` (tabla ancha con
columna `time` + `<servicio>_cpu` / `<servicio>_mem`) y
`run_dir/convert/inputs/<case_id>/<case_id>_experiment_manifest.json` (tiene la clave
`temporal_policy` con `reference`/`analysis`, cada uno `{"start":int,"end":int}`). El `diagnose_mm.py`
real (fuera de tu alcance, orquestado por el combinador externo) pasará esa tabla y ese manifest ya
leídos a tu nueva función; en tus pruebas, construye tú mismo tablas pyarrow sintéticas con esa misma
forma (no copies datos reales).

## Parte A: obligatorio

A1. Crea `mm/b0_mm/onset.py` con las funciones `median`, `signal_onset`, `finding_directions`,
    `service_onset` (adaptadas arriba para tomar `onset_rules`/`signals` como parámetro en vez de
    importar un perfil fijo, para no acoplar con `b0_dtf`). Sin ningún `import` del paquete `dtf`.

A2. En `mm/b0_mm/profile.py`, agrega la clave `"onset"` a `MM_PROFILE` con el bloque exacto de arriba
    (no cambies ningún otro valor de `MM_PROFILE`; el `profile_sha256()` cambiará, es esperado).

A3. En `mm/b0_mm/components.py`, agrega una función `topology_components(local_evidence, onsets,
    topology)` con la forma exacta de arriba (nombres de claves `T_topology`/`D_topology`). Modifica
    `compute_components(services, ranking, k8s, traces, topology, onsets=None)` (nuevo parámetro
    `onsets=None`, con valor por defecto para no romper firmas existentes si algún llamador no lo pasa
    — en ese caso `onsets={}` y el topológico no aporta nada, se comporta exactamente como hoy):
    - Calcula `local_evidence_by_service = {s: item["A"] > 0 or item["F"] > 0 for s, item in result.items()}`
      usando el MISMO `A`/`F` ya calculados en el bucle existente (el que combina `A_metrics` con
      `A_trace`, y `F_k8s` con `F_trace` — no un cálculo nuevo).
    - Llama a `topology_components(local_evidence_by_service, onsets or {}, topology)`.
    - Combina por servicio: `T_final = max(T_trace_existente, T_topology)`,
      `D_final = max(D_trace_existente, D_topology)` (equivalente a OR, ambos son 0/1; aplica el mismo
      tope `caps["T"]`/`caps["D"]` de siempre, que ya es 1, así que `max` ya respeta el tope).
    - Guarda en el resultado de cada servicio, además de `T`/`D` finales, las claves separadas
      `T_trace`, `D_trace`, `T_topology`, `D_topology` (auditable: de dónde vino cada bit). NO borres
      ninguna clave que ya exista hoy (`callers_checked`, `trace_status`, etc.).
    - Recalcula `item["total"]` con los pesos de siempre, usando el `T`/`D` FINAL (combinado).

A4. En `mm/b0_mm/diagnose_mm.py`, función `diagnose_case_mm(run_dir, cases_dir, case_id)`:
    - Lee además, desde `Path(run_dir) / "convert" / "inputs" / case_id`, los dos archivos:
      `<case_id>_metrics.parquet` (bytes, parsear con `pyarrow.parquet.read_table` desde
      `pyarrow.BufferReader`) y `<case_id>_experiment_manifest.json`. Si CUALQUIERA de los dos no existe
      o no se puede leer, degrada con gracia: trata `onsets` como `{}` para TODOS los servicios (el
      topológico no aporta nada, el resultado es igual al de hoy) — NO lances una excepción nueva, este
      caso debe seguir pudiendo diagnosticar con trazas solas igual que hoy. Si SÍ existen, léelos y
      agrega sus hashes sha256 al diccionario `hashes` existente bajo las claves `"metrics"` y
      `"experiment_manifest"` (mismo patrón que las demás claves de `hashes`).
    - Si los leíste, calcula `onsets = {s: service_onset(s, table, manifest["temporal_policy"],
      ranking, findings, MM_PROFILE["onset"]) for s in MM_PROFILE["topology"]["candidate_services"]}`
      (TODOS los candidatos de topología, no solo `services` del caso — los llamadores pueden estar
      fuera del universo de la predicción y aun así aportar su onset, igual que hace `b0_dtf`).
    - Pasa `onsets=onsets` a `compute_components(...)`.
    - Agrega `pyarrow` como dependencia si el entorno `.venv` de `mm/` no la tiene ya instalada (revisa
      primero con `../.venv/Scripts/python.exe -c "import pyarrow"`; si falla, instálala con
      `../.venv/Scripts/python.exe -m pip install pyarrow` y declara la versión instalada en el informe
      final).

## Pruebas (todo sintético)

- `onset.py`: pruebas unitarias directas de `signal_onset` (onset detectado con MAD>0, caso MAD==0 con
  el umbral de magnitud 1/5, ausencia de muestras PRE suficientes => `None`, dirección inválida => `None`)
  y de `service_onset`/`finding_directions` con un `ranking_decision`/`findings_doc` sintéticos mínimos
  (misma forma que ya usan las fixtures existentes de `mm/tests/`, revísalas antes de inventar la forma).
- `components.py`: prueba que reproduzca exactamente el caso real que motivó este cambio: dos servicios,
  ambos con `A=1` (empatados sin topología), topología `A -> B` (A llama a B), `onsets={"A": 10, "B": 20}`
  (A antes que B) => `B` obtiene `D_topology=1` (A es su llamador con evidencia) y pierde el empate contra
  `A`, que obtiene `T_topology=1` (su onset es antes que el de su único llamador comparable... ajusta el
  ejemplo si el grafo real no es A llama a B, usa el sentido correcto de `topology.callers` ya existente
  en `mm/b0_mm/topology.py`: `callers(service)` son los `source` de los edges cuyo `target` es `service`).
  Agrega también un caso donde `onsets={}` (o no se pasa `onsets`) y comprueba que el resultado es
  IDÉNTICO al cálculo actual sin el cambio (regresión de no-ruptura).
- `diagnose_mm.py`: una prueba con los dos archivos nuevos presentes (parquet sintético + manifest
  sintético) que compruebe que `hashes` incluye `"metrics"`/`"experiment_manifest"` y que el resultado
  cambia respecto a no tenerlos; y otra prueba SIN esos dos archivos en `run_dir` que compruebe que
  el resultado es idéntico al comportamiento actual (degradación sin excepción).
- Confirma que las 36 pruebas existentes de `mm/tests/` siguen pasando tal cual (o documenta
  exactamente cuál cambia de valor esperado y por qué, con el número exacto de pruebas antes/después).

## Cierre

1. `__version__ = "1.1.0"` en `mm/b0_mm/__init__.py`.
2. Entrada en `mm/CHANGELOG.md` describiendo el cambio (integración de desempate por topología,
   combinación OR con las trazas, motivo: reducir empates que persistían en los fallos de
   recursos/contenedor sin señal de trazas).
3. Actualiza `mm/README.md` si describe el cálculo de `T`/`D` (debe mencionar ahora la combinación con
   topología).
4. Ejecuta la suite completa con `../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v`
   desde `mm/` y muestra el recuento real (antes y después del cambio, si hiciste algún ajuste a pruebas
   heredadas).
5. Escribe `mm/INFORME_mm_topologia.md` con: tabla HECHO/PARCIAL/NO HECHO de A1-A4 y de cada bloque de
   pruebas; archivos creados o modificados (rutas exactas); recuento real de pruebas; cualquier duda o
   cosa que NO hiciste. No marques como hecho nada que no ejecutaste tú mismo.
