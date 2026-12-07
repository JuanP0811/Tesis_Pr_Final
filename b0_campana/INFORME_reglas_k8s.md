# Informe de implementación y verificación — reglas K8s K1–K5

## Resultado ejecutado

Implementación autónoma completada en `b0_campana/`, sin integración al ranking.
Versión del paquete: `1.0.0`. Versión de reglas: `K8S-RULES-1.0.0`.

Se ejecutó desde esta raíz el comando oficial:

```sh
python -B -m unittest discover -s tests -t . -v
```

Resultado real del proceso, código de salida **0**:

```text
Ran 44 tests in 1.029s

OK
```

Entorno comprobado mediante `python -B --version`: **Python 3.14.9**.
Las 44 pruebas son métodos unittest; los subtests no inflan ese recuento.
Todos los fixtures se construyeron en código. Los directorios temporales se
crearon dentro de esta raíz y se eliminaron mediante `TemporaryDirectory`.

## Checklist de cumplimiento

| Punto | Estado | Implementación / verificación realizada |
|---|---|---|
| A1 — Perfil congelado | HECHO | Único `RULES_PROFILE` con las seis constantes exactas; hash canónico UTF-8. Pruebas de igualdad del perfil, estabilidad y cambio del hash al alterar cada constante. |
| A2 — Entrada | HECHO | `load_case` lee únicamente los dos JSON, valida campos mínimos y estructuras consumidas, devuelve hashes de bytes originales y límites UTC epoch. Pruebas de faltantes, fechas inválidas, NaN, hashes y lecturas efectivas. |
| A3 — K1 | HECHO | Suma solo positivos, agrega pods por servicio y distingue POST vacío, cero, nuevo y previo. Cinco pruebas específicas. |
| A3 — K2 | HECHO | Unión de las dos series por tupla; resta PRE; exit code solo contextual. Ocho pruebas específicas: OOM, persistencia cruzada entre series, Completed, 137 aislado, reemplazo, ausencia normal, ausencia total y valor cero. |
| A3 — K3 | HECHO | Razones permitidas, novedad por tupla y excepción por ausencia total POST. Cinco pruebas específicas, incluido arranque normal. |
| A3 — K4 | HECHO | Máximo por timestamp entre pods, marcas distintas, límites PRE/POST y umbral del perfil. Siete pruebas específicas, con reemplazo gradual, umbral, PRE no listo y ausencias. |
| A3 — K5 | HECHO | Filtro de servicio, kind, Warning, razón y primera fase; agregación ordenada por razón. Tres pruebas específicas más ruido de campaña y fuga. K5 no cambia F. |
| A4 — Agregación F | HECHO | Flag 0/1 exclusivamente por K1–K4, tres estados de F, corroboración separada y proyección pura `f_flags`. Verificado con evidencia primaria, corroboración sola y todas no evaluables. |
| A5 — Salida determinista y CLI | HECHO | JSON ordenado, UTF-8, indentación 2, sin NaN, LF final; dos salidas comparadas byte a byte. CLI real invocada con `python -B -m rca_k8s`; creación y segundo intento con salida 2, bytes y mtime intactos. Padre inexistente rechazado. |
| A6 — Prohibiciones por inspección | HECHO | Prueba AST de todos los módulos del paquete: imports prohibidos, accesos de lectura y apertura exclusiva de salida. Las únicas llamadas a `_read_input` apuntan a los dos nombres permitidos. Prueba adicional de lecturas en ejecución sobre fixture. |
| Pruebas — mínimo K1–K5 | HECHO | Todos los escenarios mínimos solicitados están cubiertos por métodos en `tests/test_rules.py`; resultado oficial 44/44 OK. |
| Pruebas — ruido Normal | HECHO | Razones Normal de campaña en ambas fases y tipo mixto Normal/Warning: ninguna regla dispara en fixture base. |
| Pruebas — fuga | HECHO | Fixtures de PodNetworkChaos, StressChaos, NetworkChaos y CustomChaos, con nombres/razones/mensajes centinela; texto completo de salida CLI sin `Chaos` ni `PodNetworkChaos`. Snapshot también excluido. |
| Pruebas — determinismo / perfil | HECHO | Bytes idénticos, JSON con formato exacto, servicios ordenados, hash canónico estable y sensible a cambios en cada constante. |
| Pruebas — formato / CLI / A6 | HECHO | Campos requeridos y código `MISSING_WINDOW`, CLI como módulo y verificación estática de fuentes ejecutados correctamente. |
| Cierre 1 — Versiones | HECHO | `__version__ == "1.0.0"` y `RULES_VERSION == "K8S-RULES-1.0.0"`, comprobadas por prueba. |
| Cierre 2 — Changelog | HECHO | Entrada `1.0.0 — K8S-RULES-1.0.0` en `CHANGELOG.md`. |
| Cierre 3 — README | HECHO | Procedimiento exacto, entradas/salidas, reglas, errores, límites, CPU/latencia/red fuera del alcance y ausencia no es salud. |
| Cierre 4 — Ejecutar todas las pruebas | HECHO | Comando oficial ejecutado; 44 pruebas, 0 fallos, 0 errores, salida 0. |
| Cierre 5 — Informe en archivo | HECHO | Este archivo `INFORME_reglas_k8s.md` contiene checklist, archivos, resultado real y decisiones/límites. |

## Archivos creados

Rutas exactas relativas a `b0_campana/`:

1. `rca_k8s/__init__.py`
2. `rca_k8s/rules.py`
3. `rca_k8s/loader.py`
4. `rca_k8s/cli.py`
5. `rca_k8s/__main__.py`
6. `tests/__init__.py`
7. `tests/test_rules.py`
8. `README.md`
9. `CHANGELOG.md`
10. `INFORME_reglas_k8s.md`

El archivo preexistente `TAREA_reglas_k8s.md` no fue modificado.

## Decisiones explícitas, dudas y trabajo no realizado

- **Sin pendientes obligatorios conocidos** tras la ejecución indicada.
- En K1, la suma vacía PRE es 0 según la definición solicitada; POST ausente
  se representa como `restarts_post: null`, no como cero. K4 contabiliza solo
  marcas observadas. Los recuentos vacíos no declaran salud ni se imputan muestras.
- En K2/K3, la ausencia de razones permitidas es `not_triggered` si existe
  cualquier entrada `over_time.POST`; si no existe ninguna, es `not_assessable`.
  Esta excepción explícita prevalece sobre la regla general de ausencia.
- La evidencia de K2/K3 contiene todas las tuplas permitidas POST, ordenadas y
  deduplicadas; la decisión de novedad usa la diferencia con PRE. Así permanece
  visible también el contexto heredado cuando el código indica que ya estaba.
- El enunciado no define el desempate para múltiples exit codes POST del mismo
  pod/container. Se toma el máximo de manera determinista y se documenta en
  README; no afecta a los disparos. Este desempate no tiene prueba dedicada.
- Los eventos aceptados usan conteos enteros no negativos. Un conteo inválido
  se ignora; no se inventa evidencia. No se realizó una batería exhaustiva de
  todos los JSON malformados posibles, más allá de las validaciones y pruebas
  indicadas. Los eventos Normal se ignoran incluso si también listan Warning.
- La compatibilidad se ejecutó en Python **3.14.9**, no en un intérprete 3.12
  separado. El código usa únicamente API de biblioteca estándar disponibles en
  Python 3.12 o superior.
- No se ejecutó contra datos reales ni se leyó su contenido. No se usó red,
  clúster, kubectl ni instalación de dependencias. No se leyeron `.env`, carpetas
  hermanas, logs, trazas ni manifests. Las lecturas de fuentes para A6 son de
  los módulos locales del paquete, no de otros archivos de un caso.
- Las pruebas importan `subprocess` exclusivamente para lanzar la CLI local
  contra fixtures sintéticos. El paquete `rca_k8s` no lo importa.
- No se hizo integración al ranking B0, aplicación de peso/tope F, análisis CPU,
  latencia ni red; esas funciones quedan fuera del alcance solicitado.
