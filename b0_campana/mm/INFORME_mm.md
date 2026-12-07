# Informe de implementación B0-MM 1.0.1

## Corrección 1.0.1 — resultado ejecutado

**HECHO:** corregidos ambos defectos y ejecutada la suite oficial completa:
**48 pruebas aprobadas, 0 fallos, 0 errores; salida 0**. Esta sección registra
la corrección actual; el informe 1.0.0 conservado más abajo es histórico.

### Racionales y causa de la omisión original

`numeric` construía `Fraction(str, str)`, incompatible con los racionales
reales de B0. Ahora los pares se validan como enteros o cadenas decimales
de entero y se convierten mediante `Fraction(int(num), int(den))`, sin pasar
por float antes de la división. La salida se redondea a seis decimales
(`"1"/"3"` → `0.333333`) y `None` se conserva. Claves ausentes, denominador
cero, texto no numérico y componentes de tipos inválidos producen
`MmError("RATIONAL_INVALID")`, sin sustituirlos por magnitudes inventadas.

**Las pruebas originales no detectaron el defecto porque los racionales de
los hallazgos sintéticos usaban enteros, no las cadenas del formato real.**
Los fixtures sintéticos ahora incluyen `symmetric_effect`, `reference`,
`analysis`, `delta` y `mad_ratio` con pares de cadenas o null. Las regresiones
comprueban enteros grandes, valores inválidos y los números resultantes tanto
en el diagnóstico como en la evidencia de agente.

Se revisaron `diagnose_mm.py`, `agent_output.py`, `components.py` y `traces.py`:
los dos archivos intermedios consumen números ya calculados y no construyen
racionales. Trazas comparte la conversión validada, mantiene sus comparaciones
exactas y proyecta los pares como números en los hallazgos. Los umbrales del
perfil usan pares internos `n/d` de enteros. Se consultó, solo en lectura,
`diagnose/b0_diagnose/diagnose.py` como referencia de la división racional.
Se añadió `delta` a la proyección del perfil: cambia su hash, sin modificar
pesos, umbrales ni bandas.

### Batch y comprobaciones

**HECHO:** después de procesar todos los casos y escribir los agregados,
stdout contiene un JSON con `counts`, `failed_cases` y `status`. Con fallos
es `PARTIAL` y devuelve 2; sin fallos es `OK` y devuelve 0. Se conservan los
códigos específicos de `MmError`; archivo ausente se registra como
`INPUT_MISSING` y JSON corrupto como `INPUT_INCONSISTENT`, sin rutas ni mensajes
libres. Las pruebas comprueban un corrupto intermedio y los archivos del caso
posterior, además de `RATIONAL_INVALID`, `TOPOLOGY_HASH` y un batch sin fallos.
Las operaciones CLI se verificaron mediante `cli.main(argv)` en unittest;
no se afirma haber ejecutado un run real de desarrollo.

Ejecución desde `b0_campana/mm/`:

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v

Ran 48 tests in 1.152s
OK
```

Recuento actual: RationalTests 3, TopologyTests 3, TraceTests 10,
ComponentTests 7, TypeTests 4, DiagnosisTests 7, AgentTests 5,
CliFreezeTests 6, DevFormatTests 1 e InspectionTests 2: **48**.
Los temporales se crearon con `tempfile.mkdtemp(dir=mm/tests/_tmp/)`.
La suite comprobó la integridad de las fuentes hermanas antes/después.

Archivos modificados en esta corrección (todos dentro de `mm/`):
`mm/b0_mm/__init__.py`, `mm/b0_mm/diagnose_mm.py`, `mm/b0_mm/traces.py`,
`mm/b0_mm/profile.py`, `mm/b0_mm/cli.py`, `mm/tests/test_mm.py`,
`mm/README.md`, `mm/CHANGELOG.md` y `mm/INFORME_mm.md`.
Versión comprobada: `__version__ = "1.0.1"`.

## Informe original 1.0.0 — registro histórico

## Resultado y criterio de estado

Implementado el paquete `mm/b0_mm/`, con reglas multimodales, diagnóstico,
salida mínima de agente, CLI create-only y freeze. **41 pruebas ejecutadas y
aprobadas** con el comando oficial. Todas las escrituras de esta tarea se
realizaron en `mm/`; las lecturas de paquetes hermanos se limitaron a los
permitidos. No se consultaron el núcleo, fuentes de conversión/driver,
archivos de etiquetas, `.env`, red ni clúster.

HECHO significa implementado y comprobado en el alcance que indica la tabla;
PARCIAL señala una verificación externa pendiente, no una compatibilidad
presupuesta. No se ha producido ni utilizado un freeze definitivo de evaluación.

## Matriz de requisitos

| Apartado | Estado | Implementación y comprobación ejecutada |
|---|---|---|
| A1 — perfil/topología | HECHO | Perfil único con constantes y hash canónico; hash LF original, normalización CRLF, manifest ausente/discrepante y filtrado de candidatos comprobados por tests |
| A2 — trazas | HECHO | Fraction, TR-LAT, TR-ERR, estado por servicio, degradación global, exclusión de salud, raíz, hallazgos ordenados y auditoría; límites exactos y formatos dev comprobados |
| A3 — componentes | HECHO | Máximo A de entidades elegibles y trazas, F con tope, T propio, D con caller solo síntoma y arista observada; score/elegibilidad comprobados |
| A4 — tipos | HECHO | Seis tipos y unknown; precedencia, referencias métricas, K2 no OOM, K4/K5 sin tipo y red residual comprobados |
| A5 — variante/diagnóstico | HECHO | make_bands del hermano, sin desempate; diagnosed/localized_only/abstained, candidatos, alternativas, hashes, desglose, plantillas y determinismo comprobados |
| A6 — salida del agente | PARCIAL | Todos los campos solicitados y validación mínima local implementados y probados; forma completa no verificada contra agentes ni evaluador online, véase tabla de campos |
| A7 — CLI/freeze | HECHO | Tests llaman al parser/main real para diagnose, batch, freeze create/verify; create-only, tres casos con uno corrupto y freeze discrepante antes de crear salida; detección de modificaciones de copias de código/topología/freezes |
| A8 — restricciones | HECHO | Inspección de sitios de E/S y AST/imports del paquete, proyección sin texto libre y hashes de hermanos antes/después de la suite; revisión de fuentes de lecturas/escrituras explícitas |
| Pruebas oficiales | HECHO | 41 tests, 0 fallos, 0 errores; código de salida 0 |
| Cierre (1) — versión | HECHO | `b0_mm.__version__ = "1.0.0"`, comprobado por test |
| Cierre (2) — changelog | HECHO | `mm/CHANGELOG.md` escrito |
| Cierre (3) — README | HECHO | Procedimiento, reglas, constantes, empates, semántica original y límites escritos |
| Cierre (4) — ejecución | HECHO | Comando oficial y recuento real registrados abajo; smoke test del módulo ejecutado |
| Cierre (5) — informe | HECHO | Este archivo, inventario exacto, estados y dudas explícitas |
| Validación online/causal | NO HECHO | No se ha ejecutado el evaluador real, un run de evaluación ni validación contra etiquetas o clúster; no se afirma acierto causal |

## Ejecuciones realizadas

Directorio: `b0_campana/mm/`.

```text
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v

Ran 41 tests in 0.841s
OK
```

Código de salida observado: **0**. Antes se ejecutó una suite de 39 pruebas
también satisfactoria; tras ampliar cobertura y ajustar la evaluabilidad
estructural con aristas de salud se ejecutó la suite final de 41.

```text
../.venv/Scripts/python.exe -B -m b0_mm --help
usage: b0_mm [-h] {diagnose,batch,freeze} ...
```

Código de salida observado: **0**. Las operaciones de diagnose/batch/freeze
se probaron invocando `cli.main(argv)` dentro de unittest, no mediante procesos
hijos. No se importó `subprocess`.

### Recuento por grupo

| Clase de unittest | Tests | Cobertura principal |
|---|---:|---|
| TopologyTests | 3 | LF, CRLF, hash incorrecto, manifest incorrecto/ausente, candidatos |
| TraceTests | 8 | Cortes racionales bajo/igual/sobre; mínimo absoluto y count; cero; salud/raíz; errores; degradación; no disponible/vacío; forma/orden |
| ComponentTests | 7 | A máximo, entidades no elegibles y None, duplicados, F tope, T propio, D y descalificadores, elegibilidad por errores |
| TypeTests | 4 | Seis tipos/unknown, precedencia, secundarios, red residual, K2 no OOM, K4/K5 y unión por referencias elegibles |
| DiagnosisTests | 7 | Diagnóstico, localización, empate, vacío, separación por trazas, hashes y determinismo |
| AgentTests | 5 | Forma, confidence total/36, ids, máximo tres, empate cortado, vacío, contexto y rechazo de forma inválida |
| CliFreezeTests | 4 | Create-only, bytes idénticos en dos salidas, batch que continúa, freeze create/verify, discrepancia sin salida y mutaciones sobre copias |
| DevFormatTests | 1 | Tres fixtures reales leídos solo para conformidad de forma, vacío dev0002 y flags ausentes dev0001 |
| InspectionTests | 2 | Versión/perfil, integridad de hermanos y sitios de E/S/imports |
| **Total** | **41** | **Todos aprobados** |

Los subtests ejercitan más combinaciones que el número de métodos. Todos los
temporales se crean con `tempfile.mkdtemp(dir=mm/tests/_tmp/)` y se limpian al
terminar cada prueba. No se han modificado los fixtures reales ni la topología
preexistente. La prueba de freeze usa copias temporales para alterar `.py`,
topología y freeze antecesor; no modifica el paquete real.

## Inventario exacto de archivos creados

```text
mm/b0_mm/__init__.py
mm/b0_mm/profile.py
mm/b0_mm/topology.py
mm/b0_mm/traces.py
mm/b0_mm/components.py
mm/b0_mm/types.py
mm/b0_mm/variant.py
mm/b0_mm/diagnose_mm.py
mm/b0_mm/agent_output.py
mm/b0_mm/freeze.py
mm/b0_mm/cli.py
mm/b0_mm/__main__.py
mm/tests/__init__.py
mm/tests/test_mm.py
mm/tests/_tmp/.gitkeep
mm/README.md
mm/CHANGELOG.md
mm/INFORME_mm.md
```

No se incluyen como nuevos `mm/topology/topologia.txt` ni
`mm/tests/fixtures_dev/case-dev000{1,2,3}/`: ya existían y solo se leyeron.
Los archivos sintéticos de las pruebas son transitorios y no entregables.

## Forma no verificada contra los agentes

Se conoce el contrato mínimo del enunciado, no una muestra autorizada de
salida del agente ni la implementación del evaluador. La función local
`validate_agent_shape` comprueba las claves pedidas, ranking ≤3, vocabulario,
`agent_runs` dict/list, referencias de evidencia y roles; no es una ejecución
de `evaluar_online.validate` ni una copia verificada de este.

| Campo | Representación | Verificación/limitación |
|---|---|---|
| `evidence_records[].kind` | null | Forma no verificada contra los agentes |
| `evidence_records[].window` | null | Forma no verificada contra los agentes; no se inventan ventanas a partir de los agregados |
| `evidence_records[].comparisons` | null | Forma no verificada contra los agentes; magnitudes disponibles en data |
| `evidence_records[].relation` | null | Forma no verificada contra los agentes |
| `evidence_records[].entity` | null | Forma no verificada contra los agentes; service se conoce por separado |
| `evidence_records[].truncated` | null | Forma no verificada contra los agentes |
| `evidence_records[].signal` | Lista de señales en métricas; null en K8s/trazas | Señales del contrato conocidas; forma exacta de este campo no verificada contra los agentes |
| `evidence_records[].data` | Objeto con magnitudes numéricas proyectadas; PRE/POST/effect/grade en trazas | Contenido explícito del enunciado; estructura interna no contrastada con agentes |
| `evidence_records[].provenance` | Objeto regla, versión, hash; origen/operación para trazas | Procedencia local conocida; forma no verificada contra los agentes |
| `evidence_records[].caveats` | Lista de caveats fijos y TRACES_DEGRADED cuando corresponde | Forma no verificada contra los agentes |
| `agent_runs` | `{}` | Tipo dict permitido por el mínimo; no hay runs de LLM que declarar |
| `ranking[].evidence_roles` | Lista paralela de support/context | Forma solicitada implementada; no contrastada contra un agente real |

`phase="PRE→POST"`, source en metrics/kubernetes/traces, ids, observaciones y
vocabulario de failure_type siguen las instrucciones explícitas. No se
atribuye a la prioridad normalizada una probabilidad de acierto. Los nulos no
se consideran comprobación del esquema completo.

## Decisiones de interpretación y dudas registradas

1. **Agregados, no persistencia:** TR-LAT usa comparación PRE/POST, no bloques
   temporales. Es más sensible a ruido. No se cambian pesos, cortes ni bandas.
2. **Evaluabilidad y sondas:** se exige una arista dirigida al servicio y
   estado available, aunque todas sus operaciones sean sondas. Las sondas se
   excluyen de toda evidencia y calificación. Esta distinción respeta la
   condición estructural de evaluabilidad; no afirma salud.
3. **Auditoría:** arista calificada significa no excluida, destino evaluable,
   ambos counts ≥30. Con denominador p90 cero no se evalúa TR-LAT, pero sí
   puede evaluarse TR-ERR. El contador de disparadas no duplica LAT+ERR.
4. **D:** replica la condición original de caller solo síntoma. Se evalúan
   callers topológicos, y se registra por cada uno si hay arista degradada y
   si cumple A≤1/F=0/T=0. Callers fuera del universo no se presuponen sanos ni
   solo síntoma. D puede disparar pocas veces.
5. **Servicios sin spans:** adservice, cartservice y shippingservice son no
   evaluables en el entorno descrito, no sanos; no se fijan sus estados a mano,
   se consume `service_trace_status`.
6. **Tipos de red:** residuales frente a recursos y contenedor; validez causal
   no probada. TR-LAT/TR-ERR pueden seguir aportando score aunque no determinen
   el tipo. K4/K5 nunca determinan tipo.
7. **K3:** status triggered basta para crash_loop según la especificación; la
   lista CrashLoopBackOff está congelada en el perfil, sin añadir una condición
   extra al disparo de K3. K2 sin terminaciones no inventa un motivo no OOM.
8. **K4 como contexto:** aunque f_flag pueda incluir K4, sus registros llevan
   context conforme a la instrucción explícita. No se altera el score.
9. **Empates y truncación:** lexicográfico solo para serialización. Una banda
   de cuatro se representa con tres filas como máximo, conservando rango 1–4
   y tie_group común. No se selecciona una raíz por posición. El diagnóstico
   conserva todos los candidatos de la banda superior.
10. **Proyección conservadora:** no se copian notas, detalles, mensajes,
    identificadores de pods ni motivos libres de eventos. Las razones K2 se
    utilizan para tipar, sin propagarlas como texto libre. Los campos
    source/signal/reason de missing_signals se conservan porque están pedidos.
11. **Hashes:** se incluye también el hash del manifest leído; el del archivo
    topológico refleja bytes originales mientras la validación normaliza LF.
    La comprobación de hashes de hermanos cubre antes/después de la suite;
    no se afirma disponer de un snapshot histórico anterior a esta sesión.
12. **Freeze:** F0/F1/F2 se hashean como archivos opacos; no se ejecutan los
    verificadores de otras variantes. No entran hallazgos DTF en b0_mm.
    Los errores de lectura no se convierten en discrepancias ficticias:
    devuelven ERROR y exit 2; diferencias legibles dan MISMATCH y exit 2.
13. **E/S:** create-only no es una transacción de dos archivos. Un fallo físico
    de escritura puede dejar una salida parcial, que no se borra ni reintenta.
    La inspección AST controla módulos importados y sitios explícitos de E/S;
    no es un sandbox ni una prueba dinámica de todas las llamadas internas
    de la biblioteca estándar. Las rutas de salida se suministran por CLI;
    en esta tarea y las pruebas todas se mantuvieron dentro de mm/.
14. **Hermanos:** se reutilizaron make_bands y los lectores puros de entidades
    y hallazgos de b0_diagnose. No se observó un fallo de esos helpers en las
    pruebas ejecutadas. No se revisó exhaustivamente ni se modificó su lógica.

## Pendiente externo

Contrastar la forma completa contra un resultado autorizado de agentes y
ejecutar el evaluador online cuando el investigador habilite esa verificación.
El estado de A6 seguirá siendo PARCIAL hasta esa comprobación; la implementación
y el conjunto de pruebas locales están terminados.
