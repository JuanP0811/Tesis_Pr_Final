# Informe del combinador B0 + K8s

## Resultado ejecutado

Estado global: **HECHO** para A1–A6 y el cierre solicitado, bajo el contrato y
las interpretaciones explícitas al final de este informe.

Se ejecutó desde `combine/` el comando oficial:

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Resultado final observado:

```text
Ran 30 tests in 0.132s

OK
```

Recuento real: **30 pruebas, 30 satisfactorias, 0 fallos, 0 errores**.
La primera ejecución había registrado 29 pruebas, 28 satisfactorias y 1 error
en la propia inspección AST: se pedía un segmento de fuente a un nodo `Module`
sin posiciones. Se corrigió la prueba para inspeccionar la fuente directamente
y se agregó cobertura del punto de entrada `__main__`; luego se ejecutó de nuevo
la suite completa con el resultado anterior.

## Tabla de cumplimiento

| Elemento | Estado | Evidencia implementada y ejecutada |
|---|---|---|
| A1: bandas y no ranqueados | HECHO | `bands.py`; pruebas de empate, orden alfabético, ceros y universo vacío. |
| A2: combinación y consistencia | HECHO | Máximo elegible por nombre; unión de universos; refuerzo K8s; validación de flags; comprobación exacta contra grupos/ranking; aviso de duplicados y selección/abstención. Pruebas positivas y negativas ejecutadas. |
| A3: documento de predicción | HECHO | Versiones, perfil SHA-256, hashes recibidos, variantes, flags, aviso de duplicados y estados fijos. Pruebas de determinismo de bytes, ausencia de las tres cadenas prohibidas y no mutación. |
| A4: evaluación pura | HECHO | Docstring solicitada en `scoring.py`; nueve valores enumerados; casos de banda superior única, empate triple, segunda banda, no ranqueado y desconocido. Cálculos manuales contrastados. |
| A5: CLI | HECHO | Combinación y agregación; creación exclusiva; padre obligatorio; hashes de bytes; casos ordenados, faltantes y extras. Pruebas de repetición con código 2 y de carrera de creación. Punto de entrada ejecutado con `runpy`. |
| A6: restricciones verificables | HECHO | Inspección AST de todos los módulos del paquete: imports estándar y ausencia de imports prohibidos; solo dos sitios de apertura/lectura, ambos en CLI. Prueba instrumentada de los dos archivos leídos al combinar. |
| Pruebas sintéticas | HECHO | Comando oficial ejecutado; 30/30 satisfactorias. Temporales construidos y eliminados dentro de `combine/`. |
| Cierre 1: versión | HECHO | `__version__ = "1.0.0"`; versión del documento comprobada en prueba. |
| Cierre 2: historial | HECHO | `combine/CHANGELOG.md` creado. |
| Cierre 3: procedimiento y evaluación fijada | HECHO | `combine/README.md` creado con comandos, contratos, fórmulas y ejemplos. |
| Cierre 4: ejecución y recuento real | HECHO | Salida real final: 30 pruebas, `OK`, 0.132 s. |
| Cierre 5: informe en archivo | HECHO | Este archivo, `combine/INFORME_combinador.md`. |

## Cobertura de las 30 pruebas

| Grupo | Cantidad | Alcance |
|---|---:|---|
| `BandsTests` | 2 | Empates/ceros y entradas vacías. |
| `CombineTests` | 13 | Máximo elegible, duplicados, S=0→3, S=30→33, flags corruptos, consistencia correcta/incorrecta, fallback a candidatos, grupos completos más allá de top-k, tres estados de selección, predicción determinista, pureza y hash del perfil. |
| `ScoringTests` | 6 | Primera banda única, empate triple, segunda banda 2–4, no ranqueado, ausencia de bandas y servicio desconocido. |
| `CliTests` | 7 | Creación exclusiva/hashes/determinismo, padre ausente, punto de entrada, agregado con faltantes/extras, ID duplicado, JSON inválido y carrera de creación. |
| `SourceInspectionTests` | 2 | Imports/sitios de E/S por AST y lecturas instrumentadas. |
| **Total** | **30** | **Todas ejecutadas satisfactoriamente.** |

## Archivos creados: rutas exactas relativas a la raíz

1. `combine/b0_combine/__init__.py`
2. `combine/b0_combine/bands.py`
3. `combine/b0_combine/combine.py`
4. `combine/b0_combine/scoring.py`
5. `combine/b0_combine/cli.py`
6. `combine/b0_combine/__main__.py`
7. `combine/tests/__init__.py`
8. `combine/tests/test_combine.py`
9. `combine/README.md`
10. `combine/CHANGELOG.md`
11. `combine/INFORME_combinador.md`

## Interpretaciones y aspectos dudosos

- **Cantidad de métricas:** el enunciado dice «ocho», pero enumera nueve.
  Se devuelven las nueve claves indicadas, incluyendo `top_band_size` y `abstained`.
- **Tope y entrada corrupta:** `f_cap=1` se aplica mediante el perfil, pero
  `f_flag=2` se rechaza como `INVALID_F_FLAG`, conforme a la prueba exigida;
  no se normaliza silenciosamente a 1. También se rechazan tipos no enteros.
- **Servicios ausentes de K8s:** se registra flag 0 y `not_assessable`; no se
  interpreta la ausencia como evidencia negativa. El score adicional es cero.
- **Fuente del ranking original:** los grupos completos tienen prioridad sobre
  el subconjunto `ranked_candidates`, que puede estar limitado por top-k. Si no
  hay grupos se utiliza ese subconjunto; si es insuficiente para reconstruir las
  bandas completas, se lanza `CORE_CONSISTENCY`. Los IDs se resuelven tanto desde
  la entidad como desde `candidate_service`.
- **Formato del agregado:** al no fijarse nombres de claves para su contenedor,
  se usan `predictions`, `missing_cases` y `extra_cases`. Los IDs duplicados son
  un error explícito para no ocultar predicciones conflictivas.
- **Hashes del CLI:** el constructor conserva el mapa recibido; el CLI genera
  las claves `ranking_decision_v2` y `k8s`, sobre los bytes originales. El hash
  del perfil se calcula sobre JSON canónico con claves ordenadas y separadores
  compactos. Las constantes del perfil solo están definidas en un dict.
- **Alcance de la validación:** se verificó el contrato solicitado con fixtures
  sintéticos; no se hizo una validación general de esquema ni una prueba con
  datos de producción. No se afirma haber ejecutado una campaña real.
- **Ejecución del CLI en pruebas:** se llama a `main()` y se ejecuta el módulo
  con `runpy.run_module(..., run_name="__main__")`, comprobando los códigos
  `SystemExit`; no se lanzan procesos secundarios.
- **Restricciones de acceso:** las fuentes inspeccionadas y los temporales
  pertenecen exclusivamente a `combine/`; no se consultaron `.env`, las carpetas
  excluidas, archivos de etiquetas ni datos reales. Se ejecutó únicamente el
  intérprete autorizado fuera de esa carpeta. No hubo red ni acceso a clúster.
