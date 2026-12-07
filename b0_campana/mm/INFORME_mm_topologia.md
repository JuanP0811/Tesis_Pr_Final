# Informe de integración topológica de b0_mm 1.1.0

## Evidencia proporcionada por el orquestador (copia literal)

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

Estos datos son contexto recibido, no resultados recalculados durante esta tarea.

## Cumplimiento

| Bloque | Estado | Ejecución y evidencia |
|---|---|---|
| A1 | HECHO | `b0_mm/onset.py`: median, signal_onset, finding_directions y service_onset copiados con la lógica literal y reglas parametrizadas, sin imports de dtf. |
| A2 | HECHO | Única adición al diccionario MM_PROFILE: bloque onset exacto. Pesos, topes y restantes valores conservados. |
| A3 | HECHO | Función topológica literal; evidencia del A/F combinado existente; OR y total recalculado; cuatro bits auditables y campos anteriores conservados. Desactivación explícita cuando onsets está vacío, según la compatibilidad exigida. |
| A4 | HECHO | Lectura de bytes, BufferReader/read_table, manifest temporal, hashes SHA-256, onsets de todos los candidatos del perfil y paso a compute_components. Degradación atómica ante entradas ausentes, ilegibles o inutilizables. Pyarrow comprobado. |
| Pruebas onset | HECHO | 9 pruebas nuevas: mediana, MAD positivo, umbral exacto MAD cero, dirección decreciente/inválida, PRE insuficiente, ventanas, muestras no finitas, vínculos elegibles locales y mínimo onset. |
| Pruebas components | HECHO | 5 nuevas: sentido correcto del grafo y desempate, regresión de campos anteriores sin onsets, regla literal multillamador, OR/topes y evidencia A/F combinada. |
| Pruebas diagnose | HECHO | 4 nuevas: entradas presentes con hashes y cambio de resultado, ausencia con trazas, fallos parciales/corrupción/ilegibilidad y cálculo para todos los candidatos. |
| Regresión heredada | HECHO | 48 pruebas conservadas en número; ajustes de versión y aislamiento descritos abajo. Todas pasan junto con las 18 nuevas. |
| Cierre 1–3 | HECHO | Versión 1.1.0, changelog y README actualizados. |
| Cierre 4 | HECHO | Suite completa ejecutada con el comando exacto solicitado; 66 pruebas OK. |
| Cierre 5 | HECHO | Este informe local con estado, archivos, recuentos, decisiones y límites. |

## Comandos y resultados realmente ejecutados

Desde la raíz de `mm/`:

```bash
../.venv/Scripts/python.exe -c "import pyarrow; print(pyarrow.__version__)"
```

Salida: `21.0.0`. No fue necesario instalar paquetes.

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

| Ejecución | Pruebas | Duración informada | Resultado |
|---|---:|---:|---|
| Inicial, antes de cambios | 48 | 1.518 s | OK |
| Tras implementación y nuevas pruebas | 66 | 4.472 s | OK |

El número inicial real es 48, no las 36 citadas en la tarea. Las 18 nuevas se
distribuyen en 9 de onset, 5 de componentes y 4 de diagnóstico. Los subcasos
de una prueba no se cuentan como pruebas independientes.

## Cambios exactos en pruebas heredadas

En `tests/test_mm.py`:

* `DiagnosisTests.test_diagnosed`: versión esperada de `1.0.1` a `1.1.0`,
  por el cierre obligatorio. Score, tipo, estado y hashes anteriores conservan
  sus expectativas para el caso sin nuevas entradas.
* `InspectionTests.test_version_profile_and_siblings` se denomina ahora
  `test_version_profile_and_local_sources`: versión esperada `1.1.0`;
  conserva la validación del hash canónico del perfil y comprueba integridad
  de fuentes locales en vez de leer fuentes hermanas.
* `sibling_hashes`/BEFORE/tearDownModule se sustituyen por
  `local_source_hashes`/BEFORE/tearDownModule sobre `mm/b0_mm/` exclusivamente.
* `DevFormatTests.test_real_fixtures_format_only` se denomina ahora
  `test_synthetic_fixtures_format_only`, hereda TempTest y crea tres juegos de
  documentos sintéticos en `mm/tests/_tmp/`. Conserva las comprobaciones de
  estructura y estados de trazas, sin abrir fixtures_dev preexistentes.

La ejecución inicial de la suite heredada sí activó sus lecturas preexistentes
de hashes hermanos y fixtures dev. Esto se detectó al revisar su código;
no se repitieron esas comprobaciones de archivos en la suite modificada.
Los imports locales heredados de b0_diagnose/b0_combine permanecen como
dependencias de la implementación existente y se cargan al ejecutar la suite;
no se inspeccionó ni modificó su código mediante herramientas de archivos.
Por tanto, no se afirma aislamiento absoluto de las lecturas transitivas de
Python durante la ejecución. Todos los archivos editados o creados por esta
tarea están dentro de mm.

## Decisiones para inconsistencias del enunciado

1. **Mapa de onsets vacío.** La función topológica literal devuelve D=1 si hay
   evidencia local y callers con evidencia, aunque onsets sea `{}`. La tarea
   también exige que `{}` o ausencia de archivos no aporte topología. Se
   conserva la función literal y se desactivan sus dos bits al integrar cuando
   el mapa está vacío. Con un mapa no vacío cuyos valores sean todos None,
   D sigue siendo independiente del onset y puede aportar 1; T no aporta.
2. **Sentido del grafo.** Con A→B y onset(A)=10, onset(B)=20, B recibe D=1
   pero no T, y A no tiene callers: no puede recibir T. La prueba usa el ajuste
   expresamente permitido: B→A, A=paymentservice, B=checkoutservice, onset(A)=10,
   onset(B)=20. A recibe T=1/D=1 y gana 13 frente a 10. También se verifica la
   dirección temporal inversa (T=0/D=1).
3. **Identidad de salida anterior.** Se conserva el cálculo y todos los campos
   anteriores sin entradas opcionales. La salida completa incorpora las cuatro
   claves de auditoría, versión y hash del perfil nuevos, como exige la tarea;
   no puede ser byte a byte idéntica a la versión 1.0.1. La regresión compara
   exactamente la proyección de campos originales con valores esperados.
4. **Callers fuera de la predicción.** Se calculan onsets de todos los
   candidatos, verificado mediante una prueba que observa las llamadas. La
   regla literal de A3 construye evidencia local solo a partir de `result`;
   por ello, un caller fuera de ese universo no obtiene evidencia local y no
   cuenta como comparable, aunque tenga onset. Se conserva esa regla exacta;
   no se inventa un cálculo de A/F para candidatos adicionales.

## Archivos creados o modificados

Rutas relativas a la raíz de `mm/`:

| Ruta exacta | Acción |
|---|---|
| `b0_mm/onset.py` | Creado |
| `b0_mm/profile.py` | Modificado |
| `b0_mm/components.py` | Modificado |
| `b0_mm/diagnose_mm.py` | Modificado |
| `b0_mm/__init__.py` | Modificado |
| `tests/test_topologia.py` | Creado |
| `tests/test_mm.py` | Modificado |
| `README.md` | Modificado |
| `CHANGELOG.md` | Modificado |
| `INFORME_mm_topologia.md` | Creado |

Las pruebas construyen tablas pyarrow en memoria, serializan parquet sintético
y documentos JSON propios bajo `tests/_tmp/`, y limpian sus temporales.

## Alcance no ejecutado y dudas pendientes

* No se reevaluaron los 29 casos reales ni se midió una nueva tasa de acierto;
  las cifras de contexto se copiaron literalmente del orquestador.
* No se consultó ni modificó el pipeline real, sus entradas o el combinador
  externo; la integración se verificó mediante entradas sintéticas propias.
* No se utilizó red, clúster, claves de proveedores ni instalación de paquetes.
* El ejecutable `../.venv/Scripts/python.exe` es la ruta de ejecución externa
  solicitada expresamente por la tarea; no se exploró esa carpeta.
* No se eliminó el sistema de imports heredado de paquetes locales. La
  restricción absoluta de no leer fuera de mm es incompatible con ejecutar
  sin cambios esos imports; queda registrada la limitación anterior.
* No se añadió import alguno de dtf; onset y topología están implementados
  dentro de b0_mm. No se reinterpretó la regla topológica para ampliar el
  universo de evidencia local más allá de lo ordenado en A3.
