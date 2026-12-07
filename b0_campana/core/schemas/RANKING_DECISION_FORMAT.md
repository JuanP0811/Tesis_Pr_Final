# Decisión intermedia P7.2-B — contrato 1.0.0

Motor `0.1.0-p72b`; estrategia `sufficiency_gated_groups_v2` del registro P7.2 v2.
Schema: [ranking-decision.schema.json](../src/rca_b0/resources/ranking-decision.schema.json).
Configuración: [ranking_synthetic_v1.json](../configs/ranking_synthetic_v1.json).
No es el diagnóstico final ni modifica el Evidence Package Schema.

## API pura y frontera de integridad

```python
evaluate_decision(rule_run, policy, *, catalog, rule_configuration,
                  semantic_registry, technical_contracts, input_origin)
validate_decision(result, rule_run, policy, **same_dependencies)
```

`catalog` es `ValidatedFactCatalog` de P7.2-A. Las otras dependencias son los
objetos autorizados cuya identidad ya está fijada en RuleRun. Ningún argumento
es una ruta para buscar observabilidad. El validador existente de RuleRun se usa
sin cambios. Se reproduce `evaluate_catalog` íntegramente en memoria y se exige
igualdad con el RuleRun normalizado, incluida su auditoría. Esto comprueba hechos,
proofs, configuración, identidades, niveles, evaluations, invalidations y hashes;
un JSON que solo se parece al Schema no basta. No se releen Parquet.

El wrapper deduplica únicamente filas de transporte exactamente iguales por ID
antes de llamar al validador A (que sigue rechazando duplicados directamente).
Mismo ID con payload distinto aborta. Las listas raíz se ordenan canónicamente;
no se modifica el payload interno de un Finding ni su ID. El replay debe producir
el mismo conjunto único. Duplicados descartados y hash del documento recibido
quedan en audit. No se flexibiliza el contrato ni la semántica de Hito 1.

`decision_input.load_rule_run_bytes(raw, sha256=..., max_artifact_bytes=...)` es
opcional, puro y solo recibe bytes. Verifica hash/límite, JSON sin claves duplicadas
o no finitos y el validador A. Sigue aplicándose el límite adicional de 1 MiB del
parser existente; el replay completo es obligatorio al evaluar. Un launcher externo
autoriza/lee bytes; este módulo no descubre datasets ni llama a red.

## Política declarativa y aprobación

Campos obligatorios: policy_version/id, purpose, approval_status, enabled/required,
strategy, witness_templates, minimum_independent_support, alternative_generation_policy,
comparison_policy, top_k, max_selection_references. Sin pesos/defaults científicos.

Las flags enabled y required deben ser true para esta etapa completa. Falta de
campo/plantilla/aprobación requerida → CONFIG_INCOMPLETE. Tipo/dominio/propiedad
extra, plantilla repetida o estrategia desconocida → CONFIG_INVALID.

Esta versión solo activa `synthetic_only`, `fixture_defined`, input_origin=synthetic.
`approved_analysis` queda CONFIG_INCOMPLETE aunque el caller cambie las etiquetas
a approved: no hay una plantilla científica real implementada/aprobada. Capturas
con configuración sintética también fallan. Nunca se confunde ese fallo con null.

## Contratos instrumentales ya ligados a proofs

RuleRun no contiene los cuerpos de los recibos ni contratos de localización/evento.
`technical_contracts` es un mapa `proof_id → cuerpo JSON cerrado`. Cada proof debe
estar referenciado **en ese RuleRun**, existir en el registro validado y tener
`evidence_sha256 == digest(cuerpo)`. No se admiten nuevas fuentes de soporte por
ponerles un nombre. La política neutral P7.1 se aplica a inputs/config/registro y
cuerpos. Hash y recibo acreditan binding; no verdad física ni aprobación humana.

### Plantilla `owned_state_with_positive_predicate`

Única plantilla selectora implementada, provisional para fixtures:

1. R-LA.S vigente sobre una serie Metrics propia de servicio.
2. R-HC.alternative vigente, directamente positivo y con el **mismo scope y conjunto
   de Facts PRE/POST**, cuyo AST numérico cerrado coincide con la plantilla.
3. MeasurementEntry verified para esa clave: gauge, own, service, business.
4. Documento `owned_state_localization` ligado al proof measurement de R-LA.S,
   con manifest/scope/predicate_sha256 exactos, property_semantics igual a
   intrinsic_internal_state_violation, intrinsic_owner_only y excludes_remote_outcomes
   verdaderos. El documento, no el tamaño del cambio ni el nombre de la señal,
   acredita por construcción una propiedad interna que no puede ser respuesta a
   un resultado remoto. Un recurso genérico o una duración no lo sustituyen.
5. Identidad de servicio verified con su proof. Sin ella, el testigo sigue como
   contexto exploratorio y no hace al owner seleccionable.

Campos del documento: contract_version=1.0.0, kind, manifest_sha256, scope_key,
predicate_sha256, property_semantics, intrinsic_owner_only, excludes_remote_outcomes,
provenance_group, independent_of. El cierre es **solo de esa propiedad intrínseca**;
no demuestra la causa de todos los síntomas del sistema ni un mecanismo físico.
Un documento ausente no se reconstruye desde códigos/mensajes/prefijos.

El ejemplo numérico `max(PRE)<=3 AND min(POST)>=5` y E-DET de A son propiedades de
fixtures. Cambiar esos números exige cambiar versiones/config/hashes; no se propone
un umbral para CPU, memoria o fallos reales. El predicado positivo usa los mismos
Facts, por lo que es una conjunción semántica, no un segundo voto independiente.

### Puente de eventos conservador

Documento `event_population_bridge`, solo auditado: contract_version, kind,
manifest_sha256, fact_refs, event_identity_sha256, phase=POST,
coverage=complete_single_attempt_population, id_binding y population_bindings.

- `id_binding`: contrato fijo log_event_equals_span_attempt_v1, log_event_id,
  trace_id y span_id no vacíos; el ID de evento de Logs debe ser ese span de intento.
- El digest de evento es SHA-256 canónico de trace_id/span_id, no solo trace_id.
- Cada población se liga a fact_id, record_count y selection_sha256 exactos.
- Logs debe tener columna de evento declarada, cobertura completa de IDs y un único
  ID verificado en toda la población. La identidad concreta del ID único procede
  del contrato instrumental ligado al recibo; el resumen factual no la exporta.
- Traces exige client_total de **una sola fila**, con su único ejemplo ID completo
  coincidente. No se extrapola una muestra a un corpus de varias filas/intentos.
- Todos los Facts deben pertenecer a la fase/manifest/aliases autorizados del proof,
  estar referenciados en RuleRun y ser compatibles en operación.

Varios cuerpos pueden acreditar el mismo evento; se unen sus miembros y recibos.
Asignar una población completa a dos eventos distintos es error técnico. Sin
puente completo, los Facts quedan not_mergeable e independence_unknown. Este
contrato estrecho no resuelve puentes multievento o muestras parciales. Agrupar
un evento no acredita independencia entre eventos ni suma votos a la selección.

## Candidatos, apoyo y deduplicación

Se incluyen únicamente entidades presentes en `RuleRun.analytical.entities`.
Verified canonical_key une owners acreditados. Proposed/unresolved conserva la
local_key con service_key=null, incluso si su texto coincide en dos modalidades.
No se agregan servicios externos ni ceros para fuentes ausentes.

Clasificación: R-LA.S→local; R-LA.N→context; R-IM→relational; R-CF→functional;
R-PS→rpc; R-HC→contradiction/alternative; R-QA→quality. Una relación añade contexto
a sus extremos, nunca soporte propio heredado. Solo findings originales triggered,
assessable y no invalidados pueden apoyar. Las demás evaluations se conservan como
non_support_evaluations, con su estado original, no como salud/refutación implícita.

Grupos auditados:

| Capa | Clave / comportamiento |
|---|---|
| fact | fact_id; referencia compartida no suma otro apoyo |
| claim | scope, entity scope, familia/variante/claim, valor/estadístico, población/facts, parámetros del predicado, premisas usadas y función; perfiles equivalentes se consolidan |
| event | puente completo ligado; sin él, no fusionar físicamente |
| provenance | captura/fuente como inventario; independencia desconocida por defecto |
| contradiction | hypothesis_id, premisa necesaria y scope; varios refutantes no son varios castigos |

Cada grupo conserva group_id de contenido, miembros, input_count, unique_count,
reason, proof_refs e independence_status. Los conteos son auditoría, no ranking.
Los grupos de procedencia admisibles del testigo vienen del documento ligado.
Mismo grupo cuenta una vez; dos grupos solo acreditan dos si sus Facts no se
solapan y los contratos declaran la separación recíprocamente. En otro caso se
acredita como cota conservadora uno y se conserva unknown cuando afecta el mínimo.
La acreditación de adquisición/procedencia nunca afirma independencia estadística.

## Suficiencia, alternativas y selección

Ocho condiciones explícitas, conjunción trivaluada:

1. verified_service_identity.
2. own_support.
3. localization_witness.
4. critical_premises.
5. accredited_provenance_minimum.
6. material_contradictions.
7. critical_alternatives.
8. auditable_provenance.

Cada una tiene state=satisfied/not_satisfied/unknown, reason y refs existentes.
Unknown nunca pasa. Invalidations se aplica antes de deduplicar apoyo activo;
los findings refutados permanecen en excluded_finding_refs y el sidecar original.
Una refutación ajena al testigo no elimina otra evidencia válida de ese servicio.

Se procesan todos los fenómenos. Para una interacción R-CF/R-PS se generan extremos
observados de enlaces incidentes POST L3/L4 de la misma operación, a un salto,
más unresolved_origin_component. Sin enlace se conserva el owner y el componente
desconocido. La ausencia de extremo no cierra nada. Esta versión no tiene plantilla
aprobada de cierre de origen de interacción; una interacción positiva deja ORIGIN_AMBIGUOUS,
incluso si existe una observación local en otra fuente. No se hace traversal causal.

Para cambios locales, el owner y el componente no observado permanecen abiertos
salvo que el documento intrínseco cierre el alcance exacto del testigo. Otros
cambios locales sin testigo permanecen local_observation_only; no se unen por
coincidencia temporal. Una selección acotada no explica automáticamente esos otros
fenómenos. Los duplicados de alternativas se consolidan conservando todas las refs.

Se evalúa el universo completo. Cero suficientes → null; uno suficiente y sin
alternativas críticas abiertas → service key; dos o más suficientes → null y
SUBSTANTIVE_TIE. Cantidad de reglas, fuentes, caveats o magnitud no compara causas.

Presentación: sufficient_localization_hypothesis, local_observation_only,
functional_interaction_only, context_or_impact_only y observed_only (extensión para
entidades sin apoyo activo). Dentro del grupo existe empate sustantivo. Service/local
key se usa solo para serializar. `serialization_index` no es un rango causal.

top_k limita únicamente presentation.candidate_refs. candidate_services conserva
el universo y sus premisas; se registra truncamiento, grupo cortado y tamaños
completos. max_selection_references limita el conjunto de referencias indispensables
de selección, incluyendo premisas transitivas, evaluations y proofs. Si no caben,
no se publica selección ni una lista parcial de esas premisas. Este presupuesto
intermedio no es el presupuesto del exportador P7.3.

## Abstenciones y errores distintos

Taxonomía única y precedencia explicativa del registro v2:

1. OUTPUT_PREMISES_INCOMPLETE.
2. CRITICAL_PREMISE_UNVERIFIED.
3. ORIGIN_AMBIGUOUS.
4. SUBSTANTIVE_TIE (equivalente normativo al MATERIAL_TIE ilustrativo del encargo).
5. ONLY_IMPACT_SUPPORT (requiere contexto/interacción realmente observado).
6. NO_SUFFICIENT_CANDIDATE.

Se conservan razón primaria, todas las secundarias y refs. Contradicción crítica
figura en condición/premisas/invalidation y conduce a insuficiencia; no se crea otra
taxonomía paralela. Errores de Schema/hash/refs/duplicados conflictivos/configuración
abortan con BundleError; nunca producen una abstención presentada como válida.

## Salida, hashes y validación

Raíz: decision_version, decision_id, analytical_sha256, analytical, audit.
Analytical contiene política/versiones/hashes, referencia al RuleRun canónico,
candidatos/condiciones/testigos, selección o abstención, alternativas, dedup,
invalidaciones, restricciones y presentación. `observable_class` es una lista
cerrada de observaciones; `fault_family=unknown` y `mechanism_claim_status=not_established`
permanecen separados incluso si se selecciona servicio. No se afirma loss/CPU/OOM.

decision_id y hash dependen del contenido analytical, sin reloj ni orden de llegada.
Audit registra digest canónico del documento recibido (no dice ser hash de bytes
arbitrariamente formateados), digest de su auditoría, duplicados, origen, alcance y
OS_ISOLATION_NOT_VERIFIED. Los hashes de archivos de transporte pertenecen al
launcher/auditoría de ejemplos. Permutaciones y duplicados exactos son invariantes
analíticos; el hash de transporte real puede cambiar y se conserva honestamente.

JSON Schema valida forma y coherencia básica selección/abstención. Python valida
IDs/hashes y reproduce semánticamente la decisión completa con sus dependencias;
por tanto también rechaza refs inventadas, candidatos o condiciones manipuladas
aunque se recalculen sus hashes. La función pura se comprueba denegando
open/Path.open/os.open/socket después de importar los Schemas fijos empaquetados.
No hay certificación de aislamiento OS, aprobación científica o evaluación ciega.
