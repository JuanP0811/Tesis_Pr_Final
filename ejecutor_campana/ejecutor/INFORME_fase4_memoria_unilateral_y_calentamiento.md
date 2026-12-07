# Informe fase 4: memoria unilateral y calentamiento

Fecha: 2026-12-03. Versión: **0.4.2** (anterior: 0.4.1).

## Resultado

Implementados el techo unilateral de memoria y el piso de calentamiento de
600 segundos al inicio de PRE. Verificación exclusivamente local con dobles,
`tests/fake_kubectl.py`, HTTP loopback de las pruebas existentes y reloj
virtual en las pruebas nuevas. No se ejecutó kubectl real ni se contactó un
clúster real.

| Ejecución completada | Pruebas | Resultado | Duración |
|---|---:|---|---:|
| Suite inicial, antes de cambios | 175 | OK, sin errores/fallos | 228.034 s |
| Nuevas pruebas, tras implementación | 13 | OK, sin errores/fallos | 0.206 s |
| Suite final completa | 188 | OK, sin errores/fallos | 225.706 s |

Las 175 pruebas heredadas siguen pasando. Se añadieron 13 métodos de prueba;
los subtests no se cuentan como métodos adicionales.

## Cambios y decisiones

### `ejecutor/signal_check.py`

`in_band(value, band, *, metric=None)` incorpora un argumento opcional por
nombre. Para `metric="mem"`, exige valor numérico finito y `value <= high`.
CPU y las llamadas antiguas de dos argumentos conservan `low <= value <= high`.
`wait_for_steady_state` pasa la métrica que ya tiene en su bucle, por lo que
su firma no cambia. Esta elección concentra la decisión en una sola función
y conserva la compatibilidad con quienes no indican una métrica.

`band_from_baseline` conserva firma y cálculo de `(low, high)`. No cambian
las tres lecturas consecutivas, timeout ni tratamiento de muestras ausentes
o no finitas. La regla unilateral se aplica a cualquier servicio cuando se
consulta `mem`, no solo a los tres objetivos.

La constante `SIGNAL_METRICS_BY_SERVICE` y su comentario en `runner.py` no
se modificaron: `currencyservice` sigue consultando únicamente CPU en la
guarda de campaña. Las pruebas heredadas de fase 3 lo verifican.

### `ejecutor/runner.py`, `Campaign._wait_separation`

Dentro del recorrido existente de pods se añade, para cada pod con etiqueta
`app` de checkoutservice, currencyservice o productcatalogservice:

```text
floor = max(floor, parse_utc(creationTimestamp) + 600 s + pre_seconds)
```

Se utiliza el mismo snapshot devuelto por `_clean` y recibido por
`_wait_separation`; no hay una consulta adicional cuando se suministra ese
snapshot. Si no se suministra, se usa el proveedor ya existente.
Se conserva una única llamada final a `clock.sleep`, junto con los pisos por
restauración, historial, reinicios de higiene, Ready y cooldown.

Se elige siempre el timestamp actual, como permite la tarea, sin rastrear
la causa de recreación. Esto cubre restauración, higiene y recreaciones por
otros motivos, funciona tras resume y evita añadir estado persistente. Con
varios pods se aplica el máximo: el pod objetivo más joven puede gobernar.
Un pod de otro servicio no añade este piso de calentamiento.

Ejemplo comprobado: pod creado hace 120 s, PRE de 300 s y separación normal
ya satisfecha: espera adicional de 780 s. Al terminar la espera, el pod tiene
900 s; al inicio de PRE tiene exactamente 600 s. La prueba integrada de
`run_case` también verifica la edad respecto del `t_inject` efectivamente
registrado y acepta 9 MiB con banda de 16–21 MiB.

### Versión y archivos de cierre

* `ejecutor/__init__.py`: 0.4.1 → 0.4.2.
* `ejecutor/CHANGELOG.md`: entrada de esta fase y resultados ejecutados.
* Este informe: `ejecutor/INFORME_fase4_memoria_unilateral_y_calentamiento.md`.

El documento de tarea pide changelog e informe y al final restringe las
escrituras a `ejecutor/` y al árbol de tests existente. Se han ubicado ambos
archivos de cierre dentro de `ejecutor/` para cumplir esa restricción; el
`CHANGELOG.md` de la raíz conserva el historial previo.

## Pruebas nuevas por nombre

Archivo: `tests/test_fase4.py`.

### `MemoryPolicy`

1. `test_case2010_low_memory_succeeds_for_all_services`: 9 MiB frente a banda
   de 16–21 MiB, para los tres objetivos y un servicio adicional.
2. `test_memory_above_upper_bound_still_fails`: 22 MiB sigue bloqueando.
3. `test_cpu_still_requires_both_bounds`: CPU por debajo y por encima falla.
4. `test_nonfinite_or_missing_memory_never_succeeds`: NaN, infinitos, None y
   cadenas no pasan ni se convierten en cero.
5. `test_inclusive_upper_bound_and_legacy_signature`: techo inclusivo de
   memoria, ambos extremos CPU y compatibilidad bilateral de dos argumentos.

### `PodWarmup`

6. `test_recent_target_waits_for_ten_minutes_before_pre`: cada objetivo
   reciente exige 780 s; usa snapshot y una sola espera.
7. `test_old_target_preserves_larger_temporal_floor`: pods antiguos no
   alteran el piso temporal existente, de 370 s en este caso.
8. `test_youngest_target_determines_floor_not_only_entry_service`: el
   objetivo más joven gobierna aunque no sea el servicio del siguiente caso.
9. `test_recent_non_target_does_not_add_warmup`: otro servicio no añade piso.
10. `test_strict_missing_creation_time_blocks`: falta de timestamp en modo
    estricto impide continuar sin llamar a kubectl.
11. `test_invalid_creation_time_is_not_ignored`: timestamp inválido falla.
12. `test_next_case_injection_respects_recreated_pod_pre_age`: flujo completo
    posterior a una restauración previa, con memoria baja aceptada.
13. `test_hygiene_recreated_currency_also_warms_up`: flujo completo con
    recreación simulada por higiene y persistencia de `hygiene_restarts`.

## Ajuste de prueba heredada e incidencias de ejecución

Se modificó únicamente `tests/test_v1_cli.py`, método
`TestRealCliWithDoubles.setUp`: los pods del fixture pasan de edad cero a
20 minutos. Sigue siendo una edad inferior a 90 minutos, por lo que mantiene
el propósito original de evitar higiene por antigüedad. Al tener más de
10 minutos evita una espera real de 600 s en los tests de CLI con timeout de
60 s. No se cambiaron cuerpos ni expectativas de sus métodos `test_*`.
La recreación y el calentamiento recientes se prueban con reloj virtual.
Ninguna prueba heredada necesitó cambiar una expectativa de memoria baja.

Antes de ese ajuste, un intento de suite final y una ejecución diagnóstica
del módulo `tests.test_v1_cli` se interrumpieron al alcanzar el límite de
300 s de la herramienta, con errores de los tests CLI por sus timeouts.
Esas ejecuciones no se presentan como suites completadas. Tras corregir el
fixture se ejecutó desde cero la suite completa: 188 pruebas OK.

También se ejecutaron inicialmente las 13 pruebas nuevas contra el código
anterior: fallaron como se esperaba en memoria baja y piso ausente; esa
primera ejecución detectó además timestamps de fixture terminados en
`+00:00`, que se corrigieron al formato `Z` exigido por `parse_utc`. Después
de la implementación, las 13 pasaron y están incluidas en la suite final.

## Reproducción de las ejecuciones

Desde la raíz del proyecto, la suite inicial y final se ejecutaron con el
mismo comando (Bash). La redirección de temporales hace que incluso las
pruebas heredadas que especifican otro directorio creen sus temporales
dentro del árbol `tests/`. `-B` y la variable de entorno evitan escribir
bytecode, incluidos los subprocesos.

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -c 'import os, pathlib, tempfile, unittest; root = str(pathlib.Path("tests").resolve()); os.environ.update(TMP=root, TEMP=root, PYTHONDONTWRITEBYTECODE="1"); original = tempfile.mkdtemp; tempfile.mkdtemp = lambda suffix=None, prefix=None, dir=None: original(suffix=suffix, prefix=prefix, dir=root); suite = unittest.defaultTestLoader.discover("tests"); result = unittest.TextTestRunner(verbosity=1).run(suite); raise SystemExit(not result.wasSuccessful())'
```

Pruebas específicas ejecutadas:

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m unittest -v tests.test_fase4
```

## Limitaciones y alcance

* Si falta `creationTimestamp`, se aborta en modo `strict_ready_time`
  (utilizado por la construcción real de campaña). En modo no estricto se
  permite omitirlo para conservar los dobles antiguos; si está presente se
  valida y aplica siempre. No se inventa la fecha de creación.
* El piso se calcula con el snapshot actual recibido, según la simplificación
  autorizada. No añade un seguimiento continuo de recreaciones posteriores
  a ese snapshot durante las esperas.
* Las llamadas antiguas a `in_band` sin métrica siguen siendo bilaterales.
  En particular, el verificador independiente `scripts/verificar_limpieza.py`
  no pasa una métrica y conserva ese comportamiento. Adaptarlo requeriría
  modificar `scripts/`, fuera del alcance de escritura permitido para esta
  tarea; puede discrepar de la guarda de campaña al analizar memoria baja.
* Los resultados corresponden a `unittest` discovery de `tests/` (la suite
  inicial de 175 pruebas citada en la tarea) y sus 13 incorporaciones.
  No representan una validación sobre la campaña o el clúster real.
