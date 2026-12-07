# P7.3 — Pipeline B0 y contratos finales sintéticos 1.0.0

Versión de componente `0.1.0-p73`. Solo `synthetic_only` / `fixture_defined`.
No cambia Facts P7.1-B, RuleRun 1.0.0 ni RankingDecision 1.0.0. El selector sigue
siendo `sufficiency_gated_groups_v2`, no la tupla lexicográfica del borrador P7.0.

## API y separación de capacidades

- `pipeline.evaluate_pipeline(facts, extraction_audit, manifest_bytes, *,
  rule_configuration, ranking_policy, semantic_registry, technical_contracts,
  export_configuration, input_origin)` es pura después de importar contratos.
- `pipeline.finalize_pipeline(catalog, rule_run, ranking_decision, **dependencies)`
  admite objetos intermedios fijados y exige sus validadores/replay reales.
- `launcher.run_pipeline(input_root, configuration_root, output_root, *,
  synthetic_only, manifest_name='run_manifest.json', cancelled=None)` realiza I/O.
- `publishing.verify_published(output_root)` verifica completitud e integridad de
  transporte; no sustituye el replay semántico de la biblioteca.

El launcher reutiliza `extract_bundle` sin cambiarlo. Valida primero configuración,
destino y manifest pinned; P7.1 revalida el manifest internamente. Hay lecturas
adicionales del manifest para binding/detección de cambio, pero cada fuente Parquet
se lee una sola vez por corrida, con el handle/snapshot verificado de P7.1.
No se ejecuta inspect antes de extract duplicando lectura de tablas. Rules/Ranking
y finalización pura no reciben rutas ni consultan red/observabilidad.

Se usan Schemas fijos empaquetados y hashes de un conjunto fijo de módulos del
paquete al importar. Esas lecturas de código/contratos no descubren datasets. La
evaluación pura se prueba con open/Path.open/os.open/socket denegados.

## Configuración de launcher fijada por hashes

Raíz explícita con `configuration_manifest.json` cerrado:

```json
{
  "configuration_version": "1.0.0",
  "input_origin": "synthetic",
  "purpose": "synthetic_only",
  "manifest_sha256": "<SHA-256 real de los bytes del manifest>",
  "files": {
    "extraction_config.json": "<SHA-256>",
    "rule_configuration.json": "<SHA-256>",
    "ranking_policy.json": "<SHA-256>",
    "semantic_registry.json": "<SHA-256>",
    "technical_contracts.json": "<SHA-256>",
    "export_policy.json": "<SHA-256>"
  }
}
```

Los placeholders son ilustrativos, no hashes válidos ni un fixture ejecutable.
Los seis nombres son allowlist fija; no includes/plugins/rutas de configuración
arbitrarias. El launcher usa el backend de handles P7.1, límites, `check_chain`,
hash y snapshot, comprobando además hardlinks inesperados. Root explícita puede
ser absoluta; referencias internas son únicamente los nombres fijados o paths
canónicos del Manifest. Se rechazan `..`, reparse/symlink, UNC y raíces privadas.
El hash real de bytes del índice y sus seis archivos se conserva en run_report,
separado de los hashes semánticos normalizados de A/B.

`extraction_config.json` contiene todos los campos reales de ExtractionConfig;
no se deduce rol/protocolo desde nombres. Los perfiles y recibos siguen los
validadores A/B intactos. Config requerida incompleta o pending no se convierte en
abstención. `approved_analysis`/`authorized_capture` permanecen bloqueados.

`export_policy.json` cerrado, obligatorio y versionado:

- export_version=1.0.0, purpose=synthetic_only, approval_status=fixture_defined,
  input_origin=synthetic.
- max_evidences: entero >=0; no obliga a llenar el cupo.
- max_output_bytes: entero positivo, total de archivos publicados incluyendo
  reporte, completion manifest y marcador.
- max_artifact_bytes: entero positivo <=1 MiB por JSON publicado, compatible con
  el parser estricto P7.1; también se controla al verificar completitud.
- max_wall_seconds: finito positivo. Límite cooperativo efectivo = mínimo del
  export y Manifest; no constituye una cuota dura del sistema operativo.
- budget_failure_policy=abort_without_changing_decision.

Los fixtures declaran 100 evidencias, 4.000.000 bytes totales, 1.048.576 por JSON
y 120 s, exclusivamente para comprobar arquitectura. No son cuotas experimentales
aprobadas ni una calibración con pilotos. La extracción aplica los límites existentes
de bytes, filas, batch, contexto y decoded bytes del Manifest/ExtractionConfig.

## Evidence Package: copia pública exacta

[evidence-package.schema.json](../src/rca_b0/resources/evidence-package.schema.json)
es copia byte-identical del Schema público de raíz, candidato `1.0.0-rc.1`, draft
2020-12. SHA-256 de bytes:

`87b773de79495f93a1c03f868e7ee3fd6a088a7aa2364fe2c39e76a7d64ff1bf`.

El import comprueba el pin. Si falta, exportar devuelve
P6_7_PUBLIC_SCHEMA_NOT_AVAILABLE; si difiere, PUBLIC_SCHEMA_HASH_MISMATCH. No se
publica un paquete presentado como compatible. La copia no aprueba EGT/tutor ni
convierte el candidato en una versión científica congelada.

### Mapping real

1. Findings admisibles no invalidados → observación resumida factual + interpretación
   limitada de la regla. Se conserva su conjunto de Facts y receta en sidecar.
2. R-HC refutation → exclusion scoped; R-IM.O → impact; otras observaciones → context.
   Solo findings de un testigo seleccionado de B reciben localization. Ninguna
   anomalía recibe fault_identification por defecto, ni probabilidad/score nuevo.
3. Se emite por fuente cuando una afirmación referencia varias: el sidecar conserva
   todas las premisas originales. No se atribuyen observaciones ajenas a una fuente.
4. Facts aún no representados, distribution/text summaries → contexto directo,
   agrupado por clave de comparación completa. Sin filas capturadas no se fabrica
   una evidencia. R-QA sin Facts se registra como rechazo de provenance; la
   disponibilidad se conserva en signal_availability.
5. Entidad service solo con identidad verified. Owner no resuelto → other con token
   observado; entidad global → system_entity del Manifest. Sin fusión léxica.
6. signal.category usa semántica verificada business/resource; sin ella telemetry.
   No se deduce un tipo físico por el nombre.
7. Comparaciones numéricas solo con PRE/POST comparables, finitos y misma receta.
   R-LA usa su estadístico; R-HC los operandos estadísticos de su predicado. No se
   inventa baseline para CF.E. Facts descriptivos comparables pueden dar media sin
   afirmar anomalía. Delta=b-a; ratio solo a!=0 y finito; es fracción, no porcentaje.
8. unit solo con Fact documentado y registro físico confirmado de misma unidad.
   Unknown no se promueve. Scopes/muestras/nulos/unidad nativa quedan en sidecar.
9. No se exporta una relation caller/callee desde L1/L2. Esta versión conserva los
   enlaces completos en RuleRun/sidecar y omite el campo relation opcional del
   paquete: no inventa perspectivas ni dirección causal.
10. provenance usa dataset/case/alias/ventanas neutrales. end=Manifest.end_exclusive;
    la semántica exclusiva se documenta en evidence_audit, sin editar el Schema.

evidence_id es hash canónico del payload, Facts y Finding original. Se conserva
trazabilidad, no votos adicionales. Los findings invalidados nunca se exportan
como soporte. Las comparaciones/arimética/IDs/provenance se validan por replay,
además del Schema. La lista puede quedar vacía sin inferir sistema sano.

## Sidecar y preservación de premisas

`evidence_audit.json` incluye bindings: evidence_id/hash, Fact/Finding IDs, refs
representadas, fuente/hash/manifest, recetas, filtros, población, unidad y scopes;
rechazos y omitted_evidence_ids. Incluye snapshots semánticos autorizados y cuerpos
instrumentales ya ligados por proofs, para no esconder una premisa de selección.
El orden de entries/proofs se canonicaliza; no se cambian recibos ni semánticas.

Primero se incluyen evidencias de findings imprescindibles de B, después contexto.
La unión de represented_refs debe cubrir **todas** selection_evidence_refs de B,
incluyendo Facts, Findings, evaluaciones, identidad, proofs y supuestos de reglas.
Si no caben o no son exportables: EXPORT_PREMISES_INCOMPLETE, hard fail sin publicar.
No se baja silenciosamente a una abstención ni se cambia ranking/política. Para
reevaluar presupuesto en B haría falta otra configuración expresamente autorizada.

## Diagnosis

[diagnosis.schema.json](../src/rca_b0/resources/diagnosis.schema.json) es separado,
cerrado/versionado. Reutiliza tipos de candidatos/alternativas de RankingDecision
mediante URN **local** registrado; no hay resolución de schemas por red.

Conserva universo completo, grupos, tie_groups, condiciones, caveats, alternativas,
presentación y abstención de B. selected_service es idéntico; status es hypothesis
o abstained. Los evidence_refs apuntan solo a evidencias publicadas. Los refs Fact/
Finding/Proof permanecen explícitos dentro de los objetos B y se resuelven con
intermedios/sidecar publicados. Las clases observables se separan de
fault_family=unknown y mechanism_claim_status=not_established. No hay segundo ranking.

## Run report y recursos

[run-report.schema.json](../src/rca_b0/resources/run-report.schema.json), separado,
cerrado en sus campos propios y validado semánticamente contra entradas/outputs.
Las configuraciones anidadas reutilizan sus validadores cerrados reales A/B/P7.1.
Conserva IDs, versiones, build hash de archivos fijos de paquete, Schema hashes,
hashes semánticos y de transporte, configuración efectiva, aliases/filas/fases/nulos,
evaluabilidad, candidatos, evidencias/rechazos, límites, stages y warnings tipados.

wall/CPU provienen de monotonic/process_time: desde inicio del launcher hasta la
instantánea previa a construir/serializar el reporte, antes del directory commit.
No se pretende medir ahí la propia publicación posterior. Peak RSS usa el backend
P7.1: Windows GetProcessMemoryInfo, pico de vida del proceso, no pico exclusivo de
la corrida ni cuota dura. Si no se mide, null con motivo. Costo monetario null /
not_measured; llm_calls=llm_tokens=0. Un run report no es evidencia de la causa.

outputs contiene hashes de bytes de los otros ocho JSON, no de sí mismo. El
completion manifest contiene el hash del reporte; el marcador contiene el hash
del completion manifest, sin circularidad. Recursos/timing y extraction_audit no
forman parte del analytical_sha256 del pipeline. Facts, analytical A/B, diagnosis,
evidence package y evidence audit sí forman parte; repetir el input/config conserva
ese hash aun si cambian wall/CPU/RSS o el formato de transporte equivalente.

## Publicación y fallos

Nueve JSON: facts, extraction_audit, rule_run, ranking_decision, evidence_package,
evidence_audit, diagnosis, run_report, cross_reference_audit. Luego
completion_manifest.json y COMPLETED. Destino nuevo/disjunto, staging opaco exclusivo
en el mismo padre autorizado; nunca overwrite. El preflight comprueba forma,
colisión, cadena y permiso de escritura informativo; las escrituras exclusivas son
la comprobación efectiva. Una colisión de UUID no borra staging ajeno.

Se serializa estable/finito, fsync de archivos, relee/verifica contenido y replay,
verifica hashes, escribe completion manifest, verifica todos los miembros y solo
entonces marcador. Directory commit: Windows rename sin reemplazo; Linux renameat2
RENAME_NOREPLACE, si no está disponible aborta. Linux no está certificado por las
pruebas Windows. El lector exige nombre final y marcador/hash válidos: rechaza
`.p73-*` incluso si un staging previo al commit ya contiene marcador.

Si falla escritura, validación, presupuesto, cancelación, permiso o commit, se limpia
solo staging creado por esa invocación. Una caída abrupta puede dejar staging opaco
ignorado por lectores; no se promete durabilidad frente a corte de energía ni
aislamiento OS/ACL/red. No se genera failure_report opcional con IDs inventados.
La CLI emite código técnico saneado, sin traceback/rutas, con stdout vacío al fallar.

Exit 0: selección o abstención válidas. Exit 2: entrada/contrato/config/export inválidos.
Exit 3: recurso, cancelación o error interno. Inspect/extract conservan sus códigos.
No hay opción para omitir validaciones ni activar capturas reales.
