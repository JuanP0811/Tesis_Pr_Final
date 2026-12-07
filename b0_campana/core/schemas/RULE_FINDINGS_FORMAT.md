# Contrato intermedio de correlación y hallazgos P7.2-A — 1.0.0

**Motor:** `0.1.0-p72a`. **Alcance:** exclusivamente Hito 1; sin selección final.
Schema normativo empaquetado: [rule-run.schema.json](../src/rca_b0/resources/rule-run.schema.json).
Es independiente del Schema raíz de Evidence Package y no lo modifica.

## API y entradas

`rca_b0.rules.evaluate_rules(analytical, extraction_audit, manifest_bytes,
configuration, semantic_registry, *, input_origin)` devuelve un RuleRun.

Para bytes persistidos ya autorizados por el launcher:

1. `fact_catalog.load_catalog_bytes(facts_bytes, audit_bytes, manifest_bytes,
   facts_sha256=..., audit_sha256=..., max_artifact_bytes=...)`.
2. `rules.evaluate_catalog(catalog, configuration, registry, input_origin=...)`.

El loader es puro: no abre paths y no descubre archivos. El caller debe fijar los
hashes de bytes y límites antes de leerlos por un mecanismo autorizado. La API en
memoria valida la salida del extractor y su manifest; no verifica por sí misma el
contenido de los Parquet, que corresponde a P7.1. No se atribuye verdad física a
datos solo porque sus hashes sean coherentes.

La validación comprueba versiones, claves, IDs Fact y QualityIssue, hash analítico,
manifest original, configuración semántica, aliases/source hashes, disponibilidad,
ventanas/scopes, conteos, unidades declaradas, referencias de filas y auditoría de
pairing. Mismo fact_id/payload se deduplica, ID/payload contradictorios fallan.
Catálogo validado contiene snapshots canónicos inmutables; las vistas son copias.

Los errores de contrato/hash/configuración se propagan como `BundleError(code)`.
No producen un hallazgo de abstención o una salida parcial presentada como válida.

## Configuración sin defaults científicos

Ejemplo exclusivamente sintético: [rules_synthetic_v1.json](../configs/rules_synthetic_v1.json).
Sus valores son propiedades de fixtures, no parámetros aprobados para RE2-OB.

Root: config_version=1.0.0, purpose=synthetic_only|approved_analysis, profiles.
Perfil: rule_id, profile_version, family, variant, enabled, required,
approval_status, parameters y depends_on. Flags y parámetros no se completan.

- Required deshabilitado o valor inválido: CONFIG_INVALID.
- Required habilitado incompleto o no aprobado: CONFIG_INCOMPLETE técnico.
- Optional incompleto: skipped_optional, ejecución explícitamente partial.
- Regla deshabilitada: skipped_disabled, no un negativo científico.
- Config completa sin datos/semántica: blocked_data/not_assessable.
- Premisas completas: assessable + triggered|not_triggered.

Los depends_on ordenan evaluación en un DAG por etapas. Solo premisas efectivamente
utilizadas se registran como refs de hallazgos; no se multiplican apoyos por aristas.
Los parámetros y dominios siguen la matriz v2; las aclaraciones de alcance están
abajo. `input_origin` es una atestación del launcher, no un campo de la captura.
La API exige coherencia con purpose y rechaza recibos synthetic_fixture en análisis
de captura. No constituye un sandbox ni una autoridad de aprobación humana.

## Registros técnicos y pruebas

Root: registry_version=1.0.0, entries, proofs. Las entradas están scoped por
manifest hash y aliases exactos, tienen version, payload, estado y proof_refs.

Tipos: identity, comparability, measurement, protocol, roles, dependency, pairing,
hypothesis. Una entrada verified necesita un recibo cuyo kind/scope/claim_sha256
corresponda a su contenido; evidencia y recibo tienen hashes. No hay acceso a URLs,
archivos o módulos para buscar la prueba. El hash acredita integridad/binding, no
demuestra que una aseveración instrumental sea verdadera: esa autoridad pertenece
al proceso neutral que la provisiona y aprueba.

Identity no fusiona proposed/unresolved ni nombres parecidos. Conflictos verified
son errores de configuración. El nombre canónico debe ser uno observado en los
miembros de la equivalencia. Comparability explicita cinco condiciones estables;
no se deducen de igualdad de hash/columna. Measurement no puede redefinir counter
declarado como gauge ni convertir una unidad unknown en documentada.

## Correlación

- L1: co-pertenencia observada entre ejemplos de registros dentro de una traza.
- L2: conteos agregados padre-hijo certificados por el extractor.
- L3: L2 con prueba independiente de dependencia dirigida.
- L4: poblaciones paired del extractor con roles, certificados, identidad de
  operación/endpoints, conteos y digests compatibles.

L1 usa `granularity=examples_only`: aclaración del contrato inicialmente propuesto
con event/aggregate. No son eventos completos, intentos o cobertura del corpus.
Los otros vínculos usan aggregate_population; no se reconstruyen pares desde
id_examples ni se escala parentesco a RPC. No se deduplican eventos Logs/Traces
ni se afirma independencia sin un puente completo: esa capa no está implementada
como sustituto de los datos faltantes ni como ranking anticipado.

## Comparabilidad y reglas

La clave incluye manifest/source hash/alias, entidad, campo/señal, operación,
población, unidad, filtros/transformación y configuración semántica. No incluye
fase ni selección de muestras. De los filtros paired se separan tres campos
dinámicos de muestra: paired_valid_duration_population_sha256, identity_pairs y
duration_excluded_pairs. Sus valores se preservan y auditan, no se usan para exigir
el mismo conjunto PRE y POST. La igualdad de digest sí se exige entre lados de
la misma fase.

| Familia | Variantes implementadas / afirmación |
|---|---|
| R-LA | N: cambio numérico nativo; S: anomalía de medición propia acreditada, sin raíz/saturación |
| R-IM | C: contexto L2; O: asociación de impacto L3 con ancla acreditada, operación/identidad/fase compatibles |
| R-PS | client_change_server_equivalent y paired_gap_change sobre poblaciones paired certificadas |
| R-HC | refutation/alternative de predicados numéricos cerrados y scoped; invalidación solo con contrato de premisa necesario |
| R-CF | E: fallo funcional capturado; D: cambio de registros de fallo, no tasa ni porcentaje |
| R-QA | Calidad/disponibilidad/eligibilidad por dimensiones explícitas, sin selección o penalización causal |

R-IM.O requiere el vínculo acreditado en POST y ambos extremos iniciados en esa
fase: los cambios/fallos que lo anclan describen la ventana de análisis. Un vínculo
solo PRE permanece como contexto y no se declara persistente por una hipótesis.

R-LA usa la conjunción de efecto relativo y estandarizado del diseño, con valores
explícitos, sin epsilon/fallback. Unknown/counter solo permite N; no actividad de
intervalo. Floors físicos y R-PS exigen coincidencia de unidad documentada en Fact
y confirmada en registro. Duration real unknown no se promueve desde startTime.

**Aclaración paired:** `pairing_coverage_scope` es obligatorio y explícito. La
auditoría actual acredita source_phase, no denominador de elegibles por operación.
Con source_phase se informa esa limitación junto al n/digest del subconjunto
operacional. Si se requiere operation, se devuelve
PAIRING_COVERAGE_SCOPE_UNAVAILABLE. No se sustituye una cobertura por otra.

Documented_population en esta versión exige un contrato de población de registros
capturados (`population_basis=captured_records`); min_valid_fraction refiere a
n_valid/n_rows. No significa cobertura de todos los requests. Captured_second_bins
exige sus bins válidos factuales y no implica cadencia esperada de scrape.

CF interpreta solo el histograma estructurado de Traces con protocolo/atributo/
perspectiva/purpose acreditados. Códigos no mapeados y nulos permanecen desconocidos;
no son éxito. Los matches textuales de Logs no son un clasificador funcional.
No existe una variante de tasa/fracción derivada ni traducción a pérdida física.

R-HC soporta eq/le/ge/all/any/not sobre pre/post y estadísticas allowlisted, con
unknown trivaluado. Una refutación define la hipótesis como not(predicado); una
alternativa positiva necesita el predicado directamente verdadero, no exclusión.
Refutar una premisa de otro claim exige además recibo hypothesis ligado al target,
scope y hash del predicado. No puede depender del target o sus descendientes.

## Salida y estado de afirmaciones

Root: rule_run_version, analytical, audit. Analytical contiene hashes/versiones,
entities, correlations, correlation_limitations, evaluations, findings, invalidations.
Audit conserva hash analítico de entrada, duplicados ignorados, purpose y alcance.

Finding es un registro inmutable (`status=recorded`) con rule/family/variant,
claim_type, entity_scope, factual_refs, audit_refs, precondition_results, reason_code,
caveats, support_function, scope_key, config_hash, provenance, value, premise_refs.
Provenance contiene hashes de catálogo/configuración semántica, perfil, Schema y
recibos scoped aplicables. Las refs no son categorías del evaluador.

La invalidación es un sidecar analítico por finding_id, con contradiction_refs;
no altera el payload ni su ID. **Un consumidor debe excluir del apoyo los findings
invalidados y dependientes**, aunque su evaluación original disparase. R-QA se
ejecuta después de auditar esas invalidaciones. El motor no decide causa o servicio.

## Determinismo y límites

Mismos bytes/objetos de entrada y config/registros/versiones → mismo RuleRun canónico.
Permutaciones equivalentes de hechos/perfiles/recibos → mismo analytical; el audit
conserva el hash real de la entrada y puede diferir si se repaqueta el documento.
No se falsea ese hash para aparentar igualdad de artifacts distintos.

Reglas y correlación no consultan archivos/red durante evaluación. El Schema fijo
del paquete se carga al importar el módulo y se identifica por hash. El motor no
dispone de capacidades de descubrimiento; el aislamiento efectivo sigue sin
acreditarse: OS_ISOLATION_NOT_VERIFIED. Ni la API ni los tests certifican evaluación
ciega o aprobación de los parámetros. No hay ranking, selección, CLI run o salida
Evidence Package de diagnóstico en Hito 1.
