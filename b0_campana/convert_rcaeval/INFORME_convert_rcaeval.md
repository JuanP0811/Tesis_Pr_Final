# Informe de implementación: convert_rcaeval

## Resultado

Implementado el paquete aislado `case_to_pilot_rcaeval` 1.0.0, su CLI, pruebas,
README y changelog. La conversión valida cuatro entradas explícitas, conserva
los tres Parquet byte por byte y publica manifest mínimo, permiso y auditoría.

## Aislamiento efectivo

Todas las escrituras de implementación y las carpetas temporales sintéticas
están dentro de `b0_campana/convert_rcaeval/`. Fuera de esta carpeta se leyó la
tarea y únicamente los tres archivos de referencia expresamente autorizados:

- `convert/case_to_b0/convert.py`.
- `convert/case_to_b0/cli.py`.
- `core/src/rca_b0/v2/pilot_transport.py`.

No se importaron esos archivos por ruta ni se modificaron. Las pruebas importan
únicamente `PilotPermit` y `project_manifest` de `rca_b0` ya instalado, como
permite la tarea; las importaciones internas normales del paquete pertenecen a
esa ejecución autorizada. No se leyó `contracts.py` directamente porque no fue
necesario. No se leyeron los tests ni el README del conversor análogo: no figuran
en la lista de archivos autorizados, aunque se mencionan como referencia de estilo.

**No se leyó ningún archivo real de `rca_blind_runs/` en ningún momento, ni en
pruebas ni fuera de ellas.** Tampoco se exploraron las otras carpetas excluidas.
No se usaron red, clúster, claves, subprocess ni instalación de paquetes.

## Decisiones explícitas y supuestos

1. **Contradicción entre patrones de identificador.** La tarea permite
   `case-[a-z0-9]{4,32}`, pero el `PilotPermit.from_document` autorizado acepta
   sólo `case-(?:[0-9]{4,8}|dev[0-9]{4})`. No se pueden satisfacer ambos para
   todos los identificadores amplios sin modificar el consumidor. Se usa la
   intersección: los identificadores incompatibles se rechazan antes de leer o
   publicar, con `CONVERT_RCAEVAL_CASE_ID`; los del alcance, con `SCOPE`.
   No se renombra el caso ni se publica un permiso inválido. Se documenta esta
   restricción visible; las pruebas cubren identificadores amplios incompatibles.

2. **Alcance estricto.** Se rechazan duplicados y listas desordenadas, en lugar
   de corregirlas silenciosamente como hace el conversor análogo. Además, el
   máximo de 64 casos procede del contrato `PilotPermit` instalado. Los espacios
   dentro de la lista no se recortan: cada elemento debe ser un identificador.

3. **Identidad del manifest.** Se exige `manifest.case_id == nombre de DIR`.
   Un objeto de versión válida con identidad distinta no autoriza otra carpeta.
   Los campos desconocidos se descartan, incluso dentro de las ventanas.

4. **JSON defensivo.** Se rechazan claves duplicadas y NaN/Infinity. Se limita
   el manifest a 1048576 bytes, igual que la lectura de `project_manifest`.
   No se conserva ningún campo extra ni se imprime la excepción de parseo.

5. **Validación sin transformación.** Se verifica `time` int64 de métricas y
   el esquema exacto de logs; no se exige que haya señales de un servicio
   concreto ni se cierra el esquema de traces. Se inspeccionan metadatos y
   esquemas, sin leer páginas de observaciones. Por tanto, «Parquet legible» se
   interpreta como abrible por `ParquetFile` con footer/esquema legibles, no como
   decodificación exhaustiva de cada página. El piloto mantiene sus validaciones
   posteriores de datos. No hay filtrado, ordenamiento ni reserialización Parquet.

6. **Lecturas acotadas.** Cada archivo regular se comprueba por tamaño y se
   lee como máximo hasta límite + 1 para detectar un crecimiento. El mismo
   buffer leído es validado, hasheado y copiado, evitando validar una versión
   y copiar otra. No se acumulan tablas decodificadas: sólo bytes acotados de
   hasta tres Parquet y el manifest. Los otros límites se incluyen exactamente
   en el permiso; no se pretende aplicar aquí todos los presupuestos del motor.

7. **Unidades por contrato RCAEval.** Se fijan siempre metrics/logs a segundos
   y traces a microsegundos. No se hereda `logs=ns` del conversor de clúster.
   Los fixtures usan epoch 1700000000 y startTime 1700000000000123, con
   `startTime // 1000 == startTimeMillis`; las pruebas verifican magnitud y permiso.

8. **Preflight y exclusividad.** La existencia de cualquiera de los tres
   destinos se comprueba antes de abrir fuentes. `occupied` cuenta enlaces
   rotos como ocupación. Se rechazan enlaces simbólicos también en antecesores
   y contenedores de salida. No se enumeran entradas extra. Se reserva el
   directorio por `mkdir` y cada archivo por `xb`, registrándolo inmediatamente
   tras abrirlo para limpiar incluso una escritura parcial. Una colisión de
   publicación no registra ni borra el archivo ajeno. Este patrón sigue el
   modelo local del conversor autorizado; no implementa una transacción atómica
   multiproceso ni protección de descriptores contra reemplazos hostiles de
   antecesores entre comprobación y apertura.

9. **Limpieza y contenedores.** Se retiran sólo los archivos propios y se
   intenta retirar sólo los directorios creados por la ejecución. Si un
   contenedor tiene contenido ajeno se conserva. Los contenedores preexistentes
   nunca se añaden a la lista de limpieza. La auditoría es la sexta escritura:
   los cinco artefactos que enumera no la incluyen a ella misma.

10. **Auditoría determinista.** `window` contiene `reference` y `analysis`
    con `start/end` en segundos, sin inventar instante de inyección ni métricas
    derivadas. Las entradas se identifican por nombres de archivo; las salidas
    por rutas relativas POSIX. Todos los hashes de salida se calculan releyendo
    disco. Sólo `approved_root` cambia entre raíces en el permiso y sólo su
    hash derivado cambia en la auditoría. No hay marcas de reloj de ejecución.

11. **Errores y CLI.** Se añaden prefijos `INPUT`, `SCHEMA`, `PARQUET` e `IO`
    a los sugeridos por la tarea para distinguir fallos no especificados con un
    prefijo concreto. Las excepciones de SO y Arrow no se imprimen literalmente.
    `main(argv)` captura la salida de argparse para devolver 2 al invocarse en
    proceso; `__main__` convierte el valor devuelto en el código del intérprete.
    La ayuda estándar devuelve 0. No hay dependencia de `rca_b0` en producción;
    sólo las pruebas importan sus dos símbolos autorizados.

## Verificación

Comando ejecutado desde `b0_campana/convert_rcaeval/`:

```bash
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Resultado: 24 pruebas, todas correctas, código de salida 0. La salida íntegra
de la ejecución se entrega en el mensaje final, sin omitir nombres de pruebas.

La suite incluye aceptación literal de permisos de ambos propósitos y proyección
de ventanas usando el consumidor instalado, hashes de todas las entradas y
salidas, canonicalización JSON, preservación de columnas auxiliares, magnitudes
de timestamps, ambos extremos de duraciones permitidas, rechazos por esquema,
JSON, ventanas, fuentes, autorización, alcance, salida, symlinks y límites.
También incluye determinismo, sentinel que prohíbe leer fuentes con destinos
ocupados, fallo parcial en cada una de las seis escrituras, preservación de
contenedores preexistentes y carrera simulada de creación exclusiva.

Para tamaño/filas se reducen los umbrales con mocks: se prueban las mismas ramas
sin fabricar archivos de 128 MiB ni más de un millón de filas. Los valores reales
del permiso se verifican en la prueba feliz. Los symlinks de las cuatro entradas
y del directorio se intentan crear realmente; si Windows deniega ese privilegio,
se prueba la rama con `Path.is_symlink` simulado y se restaura el fixture. No hay
pruebas omitidas por ese motivo. La CLI se invoca directamente con argv y
redirección de stdout/stderr. Las carpetas sintéticas viven bajo `tests/` y se
limpian con `TemporaryDirectory`; `-B` evita crear bytecode al ejecutar la suite.
