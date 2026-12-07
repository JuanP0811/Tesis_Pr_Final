# Diagnóstico determinista B0 — versión 1.0.0

Esta capa transforma las salidas ya producidas por B0 + K8s en un diagnóstico de
**servicio + tipo de falla**, con los hallazgos estructurados que lo sustentan.
Usa exclusivamente biblioteca estándar. No ejecuta B0, no modifica sus módulos,
no consulta un clúster, no usa red, LLM, aleatoriedad ni archivos de evaluación.

## Procedimiento exacto

Todos los comandos siguientes se ejecutan **desde `diagnose/`**. El intérprete
es `../.venv/Scripts/python.exe`; `-B` evita crear archivos de bytecode.
Los nombres `ENTRADAS`, `SALIDAS` y `caso-001` son ejemplos que se deben sustituir
por ubicaciones y un identificador suministrados por el operador. Los padres de
los archivos de salida deben existir. Ningún comando crea padres implícitamente.

### 1. Ejecutar las pruebas sintéticas

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Los fixtures se construyen en código. Todo directorio temporal se crea con
`tempfile.mkdtemp(dir=...)` bajo `diagnose/tests/_tmp/` y se elimina al terminar
la prueba. No se utilizan datos reales. Resultado verificado: **49 pruebas, OK**.

### 2. Diagnosticar un caso

Se requieren estas cuatro entradas:

```text
ENTRADAS/pilot/caso-001/ranking_decision_v2.json
ENTRADAS/pilot/caso-001/heuristic_findings_v2.json
ENTRADAS/k8s/caso-001.json
ENTRADAS/predictions/caso-001.prediction.json
```

```bash
../.venv/Scripts/python.exe -B -m b0_diagnose diagnose --pilot-dir ENTRADAS/pilot/caso-001 --k8s-json ENTRADAS/k8s/caso-001.json --prediction-json ENTRADAS/predictions/caso-001.prediction.json --case-id caso-001 --out SALIDAS/caso-001.diagnosis.json
```

`SALIDAS` debe existir; el archivo final no debe existir. La segunda ejecución
contra el mismo destino devuelve **2**, sin sobrescribirlo. Una ejecución
correcta devuelve **0**. Los errores se comunican mediante códigos estables,
sin incluir rutas ni contenido de las entradas.

### 3. Crear y comprobar un congelado

El operador suministra el archivo de congelado de localización mediante
`--localization-freeze`. En un uso integrado es el `FREEZE.json` de la raíz del
proyecto; esta implementación y sus pruebas no lo han abierto. Las pruebas usan
en su lugar un archivo sintético local.

```bash
../.venv/Scripts/python.exe -B -m b0_diagnose freeze create --out SALIDAS/diagnosis_FREEZE.json --localization-freeze ENTRADAS/FREEZE_localizacion.json --run-dir ENTRADAS
../.venv/Scripts/python.exe -B -m b0_diagnose freeze verify --freeze SALIDAS/diagnosis_FREEZE.json --localization-freeze ENTRADAS/FREEZE_localizacion.json --run-dir ENTRADAS
```

El manifiesto fija:

- SHA-256 de todos los `.py` de `b0_diagnose/`, con nombres relativos al paquete.
- SHA-256 del perfil canónico y la versión del diagnóstico.
- Nombre relativo al manifiesto y SHA-256 del archivo de localización.
- Si se proporcionó `--run-dir`, su nombre relativo al manifiesto y SHA-256 de
  `summary.json` y `predictions_aggregate.json`.

No incluye relojes ni rutas absolutas. `create` es create-only. `verify` imprime
`{"status":"OK"}` con salida 0, o `{"status":"MISMATCH","differences":[...]}`
con salida 2, usando el mismo formato JSON legible que el resto de salidas.
Las diferencias son nombres de campos del manifiesto. Si `verify` omite las
rutas opcionales, resuelve las registradas respecto del archivo de congelado;
si se proporcionan explícitamente, también comprueba sus nombres relativos.

`--run-dir` es opcional en la creación. Un manifiesto creado sin él fija el
código, el perfil y la localización, pero no los resúmenes de un run.

### 4. Procesar un run completo

El directorio del run debe contener `predictions/*.prediction.json`,
`pilot/<caso>/` con los dos envelopes y `k8s/<caso>.json`.

```bash
../.venv/Scripts/python.exe -B -m b0_diagnose batch --run-dir ENTRADAS --out-dir SALIDAS/lote
```

`SALIDAS/lote` **no debe existir** y su padre sí. Se crean:

```text
SALIDAS/lote/diagnoses/<caso>.diagnosis.json
SALIDAS/lote/diagnoses_aggregate.json
```

Para verificar un congelado antes de crear cualquier salida:

```bash
../.venv/Scripts/python.exe -B -m b0_diagnose batch --run-dir ENTRADAS --out-dir SALIDAS/lote_congelado --freeze SALIDAS/diagnosis_FREEZE.json --localization-freeze ENTRADAS/FREEZE_localizacion.json
```

Con `--freeze` es obligatorio `--localization-freeze`. El batch pasa esas rutas
y su `--run-dir` al verificador. Si hay diferencias, termina con código 2 sin
crear el destino. Un run fijado en el manifiesto debe coincidir también por su
nombre relativo. Se recomienda crear el congelado con `--run-dir` para fijar sus
dos resúmenes.

Los casos se procesan por nombre de archivo en orden alfabético. Un caso fallido
se registra y el batch continúa, sin reintentos ni borrados. El agregado contiene
`diagnoses`, `counts` (incluidos los tres estados con cero cuando corresponda),
`failed_cases` con `{case_id, error_code}` y `freeze`. Este último es `null` si
no se verificó un congelado, o `{status: "OK", sha256: ...}` si se verificó.
El batch finalizado devuelve 0 incluso con casos fallidos: su detalle está en
`failed_cases`. Un error global de parámetros, destino o congelado devuelve 2.

## Reglas de tipo congeladas

El único perfil de reglas es `RULES_PROFILE` en `b0_diagnose/rules.py`.
Su hash se calcula sobre JSON con `sort_keys=True`, separadores `(',', ':')`,
`ensure_ascii=False`, UTF-8 y sin valores no finitos.

| Precedencia | Tipo de salida | Condición | Regla citada |
|---|---|---|---|
| 1 | `oom_killed` | K2 disparada y al menos una terminación con `reason == OOMKilled` | `K2` |
| 2 | `crash_loop` | K1 disparada, K3 disparada, o K2 disparada con alguna terminación no OOM | Todas las aplicables entre `K1`, `K2`, `K3` |
| 3 | `memory` | Observación con `mem` en una entidad elegible del servicio y referencia a un hallazgo disparado de ese servicio | `V2.LA.NATIVE_SHIFT[mem]` |
| 4 | `cpu` | Igual para `cpu` | `V2.LA.NATIVE_SHIFT[cpu]` |

Se elige el primer tipo con evidencia; los demás se conservan, en ese orden,
en `secondary_types`. OOM con reinicio es OOM, con `crash_loop` secundario si
K1 está disparada. K3 determina el tipo por su estado disparado, sin exigir
una segunda comprobación del motivo de espera. El perfil registra también
`CrashLoopBackOff` como motivo esperado para la evidencia K3.

K4 y K5 aportan hallazgos/corroboración, pero nunca tipo. Otras señales de
métricas se reportan sin generar un tipo. La elegibilidad se exige para inferir
tipos de métricas; no elimina los hallazgos disparados del informe.

## Unión y presentación de hallazgos

- Se leen los envelopes por `frozen_contract_view.analytical.complete_observed_entities`
  y `frozen_contract_view.findings`, respectivamente.
- Cada señal se une al hallazgo por `local_observations[].finding_refs` y
  `finding_id`. **Nunca por `derived_refs`**. Se recorren todas las entidades
  del mismo servicio, incluidas fuentes duplicadas, sin quedarse con la última.
- `findings.metrics` contiene un registro por hallazgo disparado del servicio,
  ordenado por la tupla de señales ordenadas y luego `finding_id`. Para una
  señal por observación equivale a `(signal, finding_id)`; si hay varias se
  conservan todas, sin duplicar el hallazgo. Si no hay unión, `signals` es `[]`
  y ese hallazgo no produce tipo.
- Se conservan identificadores, códigos, banderas y los campos numéricos
  solicitados. Los racionales se convierten usando `fractions.Fraction`;
  `symmetric_effect` se redondea a seis decimales numéricos. JSON no fuerza
  ceros decimales finales. `mad_ratio` puede ser `null`.
- `findings.k8s` contiene K1–K5 disparadas, ordenadas por nombre. La evidencia
  definida en el contrato se conserva con sus valores y orden de listas.
  La proyección explícita de sus campos excluye mensajes de eventos, campos
  narrativos y extensiones ajenas al esquema, incluso si aparecieran en una
  entrada. No se copian explicaciones del núcleo.
- `findings.k8s_not_triggered` conserva `{rule, status}` de las K presentes que
  no están disparadas, incluidos los estados `not_assessable`. Si una K falta
  por completo no se inventa un resultado para ella.

## Decisión y alcance

Se consume **siempre** `variants.b0_k8s`. La primera banda del contrato es la
banda superior; no se recalculan puntuaciones ni se usa `selected_service`
como desempate.

| Situación | `status` | Resultado |
|---|---|---|
| Sin bandas | `abstained` | `NO_ELIGIBLE_CANDIDATE`, sin causa ni candidatos |
| Un servicio superior con tipo | `diagnosed` | Servicio, tipo, reglas de base, secundarios y hallazgos |
| Un servicio superior sin tipo | `localized_only` | `NO_TYPE_EVIDENCE`, servicio con tipo `null` y hallazgos |
| Varios servicios superiores | `abstained` | `TOP_BAND_TIE`, causa `null` y todos los candidatos con sus tipos y hallazgos |

El motor **no distingue causa de síntoma entre servicios empatados**: en empate
se abstiene. Nunca desempata alfabéticamente ni por el tipo inferido. El orden
de servicios se conserva del contrato; ordenar casos del batch no elige ganadores.

Siempre se incluyen `top_band_services`, `alternatives` (solo servicio, score y
rango de las demás bandas) y `unranked_services`. Si algún servicio superior
no existe ni en las entidades del ranking ni en K8s, se produce
`DiagnoseError("INPUT_INCONSISTENT")`.

Los metadatos contienen versión, identificador del caso, hashes de perfil de
diagnóstico/K8s/predicción y hashes SHA-256 de las cuatro entradas. Las frases
en español y las cuatro salvedades están fijadas en el perfil:
localizar no prueba causalidad; una anomalía puede ser síntoma; no hay trazas
ni red; ausencia de evidencia no significa salud.

Las salidas JSON son deterministas: claves ordenadas, indentación 2, Unicode
UTF-8, `allow_nan=False` y salto final LF. No se agregan relojes ni rutas de
entradas. Los fragmentos de salida prohibidos por la tarea se rechazan en toda
serialización, incluso si aparecen en valores dinámicos, con `INPUT_INCONSISTENT`.
El batch verifica también los identificadores de los casos antes de crear el
destino, pues podrían aparecer en el agregado aunque fallara su diagnóstico.

## Scoring puro fijado en 1.0.0

`scoring.py` no lee archivos ni se llama desde los comandos de diagnóstico.
Su regla está escrita antes de cualquier evaluación con casos reales:

- `service_hit`: servicio de `root_cause` correcto, únicamente con estado
  `diagnosed` o `localized_only`.
- `type_hit`: además coincide el tipo.
- `strict_hit`: los dos anteriores y estado `diagnosed`.
- `abstained`: estado `abstained`.
- `candidate_hit`: solo en abstención por `TOP_BAND_TIE`, el servicio esperado
  está entre los candidatos.
- `candidate_type_hit`: además coincide el tipo de ese candidato.
- Las abstenciones nunca son acierto estricto.

`score_diagnosis(diagnosis, true_service, true_type)` devuelve esos booleanos y
`status`. Normaliza el tipo de entrada con
`{oom: oom_killed, crashloop: crash_loop, cpu: cpu, memory: memory}`;
un tipo desconocido produce `DiagnoseError("UNKNOWN_TRUE_TYPE")`.
El llamador proporciona ambos valores directamente; el paquete no busca
archivos con etiquetas de evaluación.

## Límites y detalles operativos

- La etiqueta es una inferencia determinista sustentada en reglas, no una
  demostración de causalidad entre servicios.
- No se infieren tipos nuevos, no se correlacionan trazas, no se recalcula el
  ranking y no se agrega razonamiento narrativo libre.
- Se soportan los esquemas descritos en la tarea. No es un validador general
  de todas las versiones posibles de los productores. JSON corrupto, racionales
  inválidos y errores estructurales detectados se registran como `INPUT_INVALID`.
- Un congelado fija fuentes `.py` y entradas indicadas; no fija README, tests,
  el intérprete ni cada archivo de cada caso. Los hashes por caso permiten
  identificar las entradas realmente diagnosticadas.
- La lectura de `.py` es exclusivamente para el congelado, exigido por A7;
  las demás lecturas del paquete son las cuatro entradas, los dos resúmenes
  opcionales y los archivos de congelado. No hay imports de red ni ejecución
  de procesos. Las pruebas inspeccionan imports y sitios de E/S.

## Archivos

- `b0_diagnose/__init__.py`: versión y error público.
- `b0_diagnose/rules.py`: perfil, hash y evidencia de tipo.
- `b0_diagnose/diagnose.py`: hallazgos, decisión y plantillas.
- `b0_diagnose/scoring.py`: scoring puro.
- `b0_diagnose/freeze.py`: JSON, hash, escritura exclusiva y manifiestos.
- `b0_diagnose/cli.py`, `b0_diagnose/__main__.py`: comandos.
- `tests/`: constructores sintéticos, pruebas puras, CLI, congelado e inspección.
- `CHANGELOG.md`: historial.
- `INFORME_diagnostico.md`: matriz de cumplimiento y ejecución observada.
