# B0-DTF 1.0.0

Variante determinista `b0_dtf` para reportar junto a `b0_core` y `b0_k8s`:

```text
S_dtf = 10·A + 3·F + 2·T + 1·D
```

Los parámetros y las plantillas están en el único diccionario `DTF_PROFILE`.
El paquete consume los resultados ya calculados de B0 y K8s; añade evidencia
temporal y de dependencias a la puntuación. No ejecuta experimentos.

## Procedimiento exacto

Ejecutar desde `b0_campana/dtf/`, con el intérprete del proyecto. En los ejemplos,
`RUN`, `FILE0`, `FILE1` y los destinos son argumentos que se sustituyen por rutas
del montaje. Durante esta entrega solo se han utilizado fixtures bajo
`dtf/tests/_tmp/`. Los padres de todos los destinos deben existir.

### 1. Verificar la instalación con datos sintéticos

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Las pruebas crean sus directorios mediante `tempfile.mkdtemp(dir=...)` bajo
`tests/_tmp/` y los eliminan al finalizar. No requieren red ni clúster.

### 2. Diagnosticar un caso

```bash
../.venv/Scripts/python.exe -B -m b0_dtf diagnose --run-dir RUN --case-id ID --out RESULTADO.json
```

`RESULTADO.json` no debe existir. Un destino existente o un padre inexistente
produce código de salida 2, sin reemplazar ni crear el padre.

La API equivalente es:

```python
from b0_dtf.diagnose_dtf import diagnose_case_dtf
diagnosis = diagnose_case_dtf(run_dir, case_id)
```

### 3. Crear y verificar un congelado

```bash
../.venv/Scripts/python.exe -B -m b0_dtf freeze create --out DTF_FREEZE.json --localization-freeze FILE0 --diag-freeze FILE1 --run-dir RUN
../.venv/Scripts/python.exe -B -m b0_dtf freeze verify --freeze DTF_FREEZE.json --localization-freeze FILE0 --diag-freeze FILE1 --run-dir RUN
```

`create` es create-only. El snapshot incluye cada `.py` de `b0_dtf/`, el hash del
perfil, el hash de la topología, los dos congelados previos y los archivos
`RUN/summary.json` y `RUN/predictions_aggregate.json`. Solo almacena nombres
relativos lógicos y hashes, sin fechas ni rutas absolutas.

`verify` devuelve `{"status":"OK"}` y exit 0, o `status: MISMATCH` con
`differences` y exit 2. Los JSON se imprimen con indentación canónica.
Un congelado ilegible y una entrada ausente se notifican como discrepancias.
La verificación compara contenido; no es una firma de autenticidad.

### 4. Procesar un lote

```bash
../.venv/Scripts/python.exe -B -m b0_dtf batch --run-dir RUN --out-dir SALIDA
../.venv/Scripts/python.exe -B -m b0_dtf batch --run-dir RUN --out-dir SALIDA_CONGELADA --freeze DTF_FREEZE.json --localization-freeze FILE0 --diag-freeze FILE1
```

Los directorios de salida no deben existir. Si se indica `--freeze`, son
obligatorios los otros dos congelados. Se verifica antes de crear la salida.
Una discrepancia termina con exit 2 sin crear el directorio.

Se recorren alfabéticamente `RUN/predictions/*.prediction.json`. El lote produce:

* `SALIDA/diagnoses/ID.diagnosis.json`: un archivo por caso completado.
* `SALIDA/diagnoses_aggregate.json`: diagnósticos ordenados, `counts` para
  `diagnosed`, `localized_only`, `abstained`, y `failed_cases` con códigos estables.
* `SALIDA/dtf_components.json`: `cases[ID][servicio]` con el desglose de todos
  los candidatos declarados, incluidos los de puntuación cero, y de cualquier
  servicio adicional del universo de la predicción. Incluye `weights` y
  `failed_cases`. Un caso ilegible no tiene desglose parcial inventado.

Un caso fallido queda registrado y el lote continúa, sin reintentos. Un lote
terminado devuelve exit 0 incluso si hay casos fallidos; se debe consultar
`failed_cases`. Un fallo global devuelve exit 2. Nunca se borran salidas ni se
reanuda un destino preexistente.

## Entradas y contratos

Para un caso `ID` solo se leen:

1. `RUN/convert/inputs/ID/ID_metrics.parquet`.
2. `RUN/convert/inputs/ID/ID_experiment_manifest.json`.
3. `RUN/pilot/ID/ranking_decision_v2.json` y
   `RUN/pilot/ID/heuristic_findings_v2.json`.
4. `RUN/k8s/ID.json`.
5. `RUN/predictions/ID.prediction.json`.
6. La topología declarada de este paquete.

El congelado lee además las fuentes del paquete, los archivos de freeze
explícitos y los dos agregados del run. El paquete solo escribe en los destinos
CLI. Las rutas de los hermanos se calculan desde `__file__`: raíz del proyecto,
`combine/` y `diagnose/` se añaden a `sys.path`. No hay rutas fijas del equipo.

La topología `topology/topologia.txt` se conserva byte a byte y se verifica contra
SHA-256 `ad7b8bb492cdfb04e74491586c3d50da7a309fd017b7054b04819ef466c09f8f`.
Se toleran CRLF y solo cuentan aristas entre los diez candidatos, sin autoaristas.
Se excluyen extremos como `loadgenerator`, `redis-cart` y
`shoppingassistantservice`. `callers(S)` son los candidatos que llaman a S,
no los servicios a los que llama S.

## Evidencia local, A y F

* `A(S)` es el máximo de `components.A.value` entre entidades elegibles de S;
  `null` equivale a cero. Se confía en el cap 0..3 del productor B0.
* `F(S) = min(1, f_flag(S))`; si no aparece S en K8s, es cero.
* `local_evidence(S) = A(S)>0 o F(S)==1`.
* La unión hallazgo→señal usa únicamente `finding_refs` de observaciones locales
  de entidades elegibles del servicio. No se usan `derived_refs`.

## Convención fija de onset

1. Se consideran `cpu` y `mem` con al menos un hallazgo `triggered` asociado al
   servicio y a la señal. Se usan por separado `increase` y `decrease`;
   `unchanged` se ignora. No se infiere una dirección a partir de A o F.
2. PRE es `[reference.start, reference.end)` y POST es
   `[analysis.start, analysis.end)`. Se ordenan las marcas temporalmente.
3. Se descartan nulos y valores no finitos. PRE necesita al menos tres muestras.
   Cada valor finito se convierte con `Fraction(x)`, preservando exactamente el
   float almacenado; no se redondea su representación decimal.
4. `m0 = mediana(PRE)` y `MAD0 = mediana(|x−m0|)`. Para cardinal par se promedian
   las dos centrales con aritmética racional.
5. `diff=x−m0` en aumento; `diff=m0−x` en descenso. Si `MAD0>0`, debe cumplirse
   `diff>3·MAD0`, estrictamente. Con `MAD0=0`, se exige `diff>0` y
   `diff/(|x|+|m0|) >= 1/5`; denominador cero no desvía.
6. Onset de una dirección/señal es la marca de la primera de dos muestras POST
   consecutivas que desvían. La consecutividad se mide en la **serie filtrada**:
   un nulo o no finito se salta y no interrumpe la secuencia. Una muestra válida
   que no desvía sí la interrumpe. No se exige separación exacta de 15 segundos.
7. Onset de S es el mínimo entre las direcciones y señales definidas. Columna
   ausente, PRE insuficiente o ausencia de una pareja válida no aporta onset.
   Si no queda ninguno, es `null`.

## Tabla de reglas T y D

Sea `Cs={C en callers(S): local_evidence(C) y onset(C) definido}`.

| Regla | Condición para valer 1 | En otro caso |
|---|---|---|
| D | S tiene evidencia local y al menos un caller tiene evidencia local | 0 |
| T | S tiene evidencia local, onset(S) definido, Cs no vacío, y onset(S) < onset(C) para **todo** C de Cs | 0 |

Un caller con evidencia pero sin onset aporta a D y se omite de las comparaciones
de T. Igualdad de onsets nunca activa T. Sin evidencia local, T=D=0. Sin callers,
T=D=0. Las reglas no son transitivas: solo se usan aristas declaradas directas.

Ejemplos sintéticos verificados: a igual A=1 y F=0, D por sí solo separa 11 de 10;
a igual A, F y D=1, T separa 13 de 11. Los empates con componentes idénticos
permanecen como abstención.

## Bandas y diagnóstico

El universo rankeable es la unión de bandas y `unranked` de `variants.b0_k8s`.
La evidencia de callers se calcula también fuera de ese universo, para los
candidatos de la topología. Se reutiliza `b0_combine.bands.make_bands(scores)`:
solo totales positivos forman bandas; los ceros quedan en `unranked`.

La primera banda selecciona solo si contiene un servicio. Sin bandas, la razón
de la variante es `NO_ELIGIBLE_CANDIDATE`; con empate superior,
`TOP_PRIORITY_TIE`. Ordenar nombres solo estabiliza la representación.

Se pasa una copia de la predicción a `b0_diagnose.diagnose.diagnose_case`, con
`variants.b0_k8s` reemplazada por la variante DTF. Su resultado mantiene su
contrato de diagnóstico y añade:

* `diagnosis_variant: "b0_dtf"`, `dtf_version`, `dtf_profile_sha256`.
* `dtf_inputs_sha256`: hashes de los siete archivos de entrada del caso,
  contando la topología; `inputs_sha256` conserva los cuatro del diagnóstico
  original (ranking, hallazgos, K8s, predicción).
* `score_breakdown`: A, F, T, D, onset, evidencia local, callers con evidencia,
  pesos y total de cada servicio de `root_cause` o `candidates`.
* `statement_dtf`: una de las tres plantillas congeladas. Para `localized_only`
  se usa la plantilla de puntuación del servicio único.

El diagnóstico hermano llama a su empate `TOP_BAND_TIE`; este campo se conserva.
No debe confundirse con `TOP_PRIORITY_TIE` de la variante. Los archivos originales
de predicción siguen sirviendo para comparar `b0_core` y `b0_k8s` con estos
diagnósticos identificados como `b0_dtf`.

La salida es JSON UTF-8, claves ordenadas, indentación 2, caracteres Unicode,
sin valores no finitos y con salto final LF. No contiene relojes ni rutas del
montaje. Los errores usan códigos, no mensajes libres de excepciones. Se rechaza
contenido con los fragmentos prohibidos del contrato.

## Qué cubre y limitaciones

* Cubre prioridad temporal local, coexistencia de evidencia en dependencias y
  auditoría de su contribución a la puntuación, sin cambiar pesos ni umbrales.
* **Faltan callers en servicios de entrada:** por ejemplo, `frontend` tiene
  T=D=0 al excluir `loadgenerator`. Es una limitación declarada.
* **La propagación no siempre va callee→caller:** un fallo de un caller puede
  reducir la carga de sus callees. Estas reglas no demuestran causalidad.
* **El onset a 15 s es grueso y sensible al ruido.** Los nulos se saltan por
  convención; una secuencia filtrada puede abarcar un hueco temporal largo.
* No se reconstruyen dependencias ausentes ni se usan trazas, contratos nuevos,
  logs o mensajes libres de eventos. La topología es estática.
* F puede activar evidencia sin ofrecer onset; en ese caso no basta para T.
* No se calibra con datos reales ni se promete eliminar todos los empates.
* Se ha reproducido una discrepancia del hermano: `service_findings()` agrega
  señales desde entidades no elegibles. Eso puede ampliar las señales mostradas
  en el diagnóstico heredado; el onset DTF sí filtra correctamente. Véase
  `INFORME_dtf.md` para evidencia y alcance.
