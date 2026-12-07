# Informe de entrega B0-DTF 1.0.0

## Resultado ejecutado

Implementación y verificación realizadas exclusivamente con fixtures sintéticos.
Todas las escrituras de esta entrega están en `dtf/`. Se leyeron las bibliotecas
permitidas para conocer/reutilizar contratos y la topología declarada. No se
utilizaron datos reales, red ni clúster.

Comando oficial ejecutado desde `b0_campana/dtf/`:

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Resultado final observado:

```text
Ran 54 tests in 1.923s

OK
```

Recuento: **54 pruebas, 0 fallos, 0 errores**. Las pruebas invocan la CLI mediante
su función `main(argv)` y verifican también la entrada de módulo mediante
`runpy.run_module("b0_dtf", run_name="__main__")`; no crean subprocesos. El proceso
del comando oficial sí se ejecutó con el intérprete indicado y `-B`.

## Matriz de cumplimiento

| Apartado | Estado | Evidencia ejecutada / entregada |
|---|---|---|
| A1 Perfil congelado | HECHO | Dict único, versión 1.0.0, hash JSON canónico; topología original CRLF y hash exacto comprobados; archivo alterado rechaza con `TOPOLOGY_HASH` |
| A2 Evidencia local, A y F | HECHO | Máximo entre elegibles, null→0, ausencia→0, cap F y evidencia F-only probados |
| A3 Onset | HECHO | Aumento/descenso, MAD positivo/cero, umbral estricto/inclusivo según regla, 1/5 exacto, medianas pares, floats binarios, ventanas semiabiertas, nulos/no finitos, mínimo señal/dirección, unión por finding_refs elegibles |
| A4 T/D y total | HECHO | Ocho escenarios exigidos, varios callers, caller sin onset, peso D aislado y peso T aislado; igualdad de onset no activa T; fórmula total comprobada |
| A5 Variante y diagnóstico | HECHO | Constructor hermano real; empate persistente; llamada real envuelta para comprobar argumentos; predicción en disco intacta; hash del diagnóstico hermano antes/después; campos y plantillas comprobados |
| A6 CLI | HECHO | Entrada de módulo; create-only individual/lote; padre ausente; lote de 3 casos (diagnosticado, empate, corrupto); continúa tras error; auditoría completa; freeze válido y discrepante previo a salida |
| A7 Congelado | HECHO | create/verify, create-only, cambios en fuente y adición de fuente, topología, ambos freezes previos, perfil y ambos agregados; todo cambio destructivo sobre copias temporales |
| A8 Restricciones de E/S | HECHO | Inspección AST de imports y sitios de E/S; prueba que intercepta lecturas del diagnóstico y limita exactamente sus siete archivos; escrituras solo en destinos CLI; ninguna importación de red o subprocesos |
| Pruebas sintéticas | HECHO | 54 pruebas oficiales aprobadas; mkdtemp bajo `dtf/tests/_tmp/`; limpieza automática de fixtures |
| Determinismo y contenido | HECHO | Dos ejecuciones producen bytes idénticos; LF final, Unicode, claves ordenadas, sin NaN; inspección de todos los JSON de un lote para fragmentos prohibidos; sin rutas del montaje |
| Cierre: versión | HECHO | `dtf/b0_dtf/__init__.py`: `__version__ = "1.0.0"` |
| Cierre: documentación | HECHO | README con comandos, contratos, tabla T/D, onset y límites; CHANGELOG e informe presente |
| Evaluación en casos reales o mejora empírica de los 8 empates originales | NO HECHO | Fuera de esta ejecución: solo se autorizan fixtures sintéticos; no se afirma una tasa de mejora real |

## Archivos creados (rutas relativas exactas desde la raíz)

### Paquete

1. `dtf/b0_dtf/__init__.py`
2. `dtf/b0_dtf/profile.py`
3. `dtf/b0_dtf/topology.py`
4. `dtf/b0_dtf/onset.py`
5. `dtf/b0_dtf/components.py`
6. `dtf/b0_dtf/variant.py`
7. `dtf/b0_dtf/diagnose_dtf.py`
8. `dtf/b0_dtf/freeze.py`
9. `dtf/b0_dtf/cli.py`
10. `dtf/b0_dtf/__main__.py`

### Pruebas

11. `dtf/tests/__init__.py`
12. `dtf/tests/helpers.py`
13. `dtf/tests/test_rules.py`
14. `dtf/tests/test_integration.py`
15. `dtf/tests/_tmp/.gitkeep`

### Documentación

16. `dtf/README.md`
17. `dtf/CHANGELOG.md`
18. `dtf/INFORME_dtf.md`

`dtf/topology/topologia.txt` ya existía y se conserva. Su hash verificado es
`ad7b8bb492cdfb04e74491586c3d50da7a309fd017b7054b04819ef466c09f8f`.
Los JSON, Parquet y copias de fuentes usados en las pruebas fueron temporales
bajo `dtf/tests/_tmp/`; no se entregan como resultados de casos reales.

## Cobertura concreta de las pruebas

| Grupo | Cantidad | Cobertura principal |
|---|---:|---|
| `TopologyTests` | 4 | Hash, CRLF, 14 aristas candidatas, callers, exclusiones, autoaristas/duplicados, perfil/versión |
| `OnsetTests` | 13 | Ambos sentidos, ambas ramas MAD, dos muestras, huecos filtrados, PRE, mínimos, exactitud Fraction y asociaciones |
| `ComponentTests` | 14 | Ocho escenarios mínimos, múltiples callers, A/F, bandas, vacío, pesos por separado y empate residual |
| `DiagnosisTests` | 8 | Hermano real, copias, hashes, empate/vacío/localización, determinismo, lecturas, contenido, discrepancia del hermano |
| `CliTests` | 6 | Create-only, entrada módulo, lote de 3 casos, padres, verificación previa, lote congelado válido |
| `FreezeTests` | 7 | Snapshot canónico, fuentes/topología/freezes/perfil/agregados, entradas ausentes y congelado corrupto |
| `SourceInspectionTests` | 2 | Imports/sitios E/S por AST y contenido de todos los archivos JSON del lote |
| **Total** | **54** | **Aprobadas** |

## Observaciones, decisiones y puntos dudosos

### Discrepancia reproducida del paquete hermano

En `diagnose/b0_diagnose/diagnose.py`, `service_findings()` recorre todas las
entidades del servicio para proyectar señales de las observaciones locales,
sin comprobar `eligible`. En cambio, la clasificación `type_evidence()` de su
archivo `rules.py` sí comprueba elegibilidad.

La prueba
`DiagnosisTests.test_observed_sibling_signal_projection_includes_ineligible_entities`
añade una entidad no elegible que asocia `mem` al mismo `finding_id` activo de
una entidad elegible con `cpu`. Resultado observado:

* La unión DTF da `cpu: increase` y ninguna dirección `mem`, como exige la tarea.
* El diagnóstico heredado muestra `signals: ["cpu", "mem"]` en ese hallazgo.
* El hash de la fuente hermana permanece idéntico antes y después.

Esta es una discrepancia de presentación de evidencia heredada; puede ampliar
las señales mostradas. No se ha corregido ni subclasificado el hermano. A, T y D
de esta variante usan la elegibilidad requerida. No se han observado otros
fallos de los paquetes hermanos en la ejecución sintética.

### Diferencia de nombres de abstención entre contratos

La variante tiene `TOP_PRIORITY_TIE`, como se solicita. El diagnóstico hermano
genera `TOP_BAND_TIE`; se conserva su respuesta y se añaden los campos DTF. La
prueba de empate comprueba ambos contratos en sus respectivos niveles. No es un
desempate adicional ni una selección por orden alfabético.

### Universo de clasificación y auditoría

Solo los servicios presentes en bandas o `unranked` de la predicción forman la
variante. Se calculan además los candidatos de la topología para que un caller
con evidencia fuera del universo de clasificación no quede ignorado. El archivo
de auditoría contiene todos esos desgloses; `score_breakdown` del diagnóstico
contiene exactamente los servicios de `root_cause` y `candidates`.

### Lotes con errores

El lote sintético tiene un archivo K8s corrupto. Queda registrado con
`INPUT_INVALID`; los otros dos casos se completan. No se entrega un desglose
parcial para el caso ilegible. Los agregados contienen la lista explícita de
fallos y se preserva el criterio de no reintentar ni borrar. El código 0 indica
que el lote terminó; no implica que todos sus casos sean válidos.

### Historia de verificación

La primera ejecución oficial corrió 49 pruebas: 48 aprobadas y una falló por
una expectativa incorrecta del fixture de descenso. Con mediana PRE=10 y MAD=1,
la muestra POST=6 cumple `10−6>3`, por lo que onset=45 era correcto. Se sustituyó
esa muestra por 7 para comprobar el borde estricto y onset=60. No se cambió la
regla de onset. Se añadieron pruebas específicas de la discrepancia hermana,
congelado corrupto, mediana par y contribuciones aisladas T/D. La siguiente
ejecución oficial aprobó las 54 pruebas indicadas arriba.

## Limitaciones declaradas

1. Faltan callers en servicios de entrada: `frontend` queda con T=D=0 porque el
   generador de carga se excluye del conjunto candidato.
2. La propagación no siempre va callee→caller: un fallo de un caller puede
   reducir la carga de sus callees, y la precedencia observada no prueba causa.
3. El onset a 15 s es grueso y sensible al ruido; las muestras nulas se saltan
   por convención y pueden producir parejas separadas por huecos largos.
4. La topología es estática y solo se aplican dependencias directas. No se
   infieren aristas, direcciones ni onsets que no estén sustentados.
5. Con evidencia solo F puede activarse D sin que exista onset para T. Onsets
   iguales no aportan precedencia estricta. Empates residuales se abstienen.
6. No se ha medido el resultado sobre los ocho casos originales ni sobre otros
   datos reales. Las separaciones demostradas son exclusivamente sintéticas.
