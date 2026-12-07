# b0_drive 1.0.0

Driver secuencial de conversión → piloto B0 → reglas K8s → combinación,
con congelado reproducible de fuentes y entorno. Solo biblioteca estándar
en este paquete; los subprocesos reales usan las dependencias ya instaladas
en el entorno del proyecto. No necesita red ni clúster.

## Preparación y congelado

Todos los comandos siguientes se ejecutan **desde `b0_campana/drive/`**.
Ejemplos para PowerShell. Las carpetas de trabajo deben existir y estar vacías.
`$CasesRoot` debe sustituirse por la carpeta del exportador que contiene las
subcarpetas de los casos autorizados; no se ejecutó sobre datos reales durante
esta implementación.

```powershell
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
../.venv/Scripts/python.exe -B -m b0_drive freeze create --out FREEZE.json
../.venv/Scripts/python.exe -B -m b0_drive freeze verify --freeze FREEZE.json
```

`freeze create` es create-only: nunca sustituye un archivo existente. Conservar
el archivo aprobado; modificar fuentes, recursos o versiones requiere otro
congelado y su revisión. El JSON incluye hashes SHA-256 de las fuentes y
recursos solicitados, perfiles originales importados de K8s/combinador,
RULES_VERSION, `sys.version` y metadatos de cinco distribuciones relevantes
(`null` si alguna no está instalada). No contiene relojes ni rutas absolutas.
`verify` devuelve 0/`OK` o 2/`MISMATCH` con claves añadidas, faltantes o cambiadas.

## Dry-run de desarrollo

Este dry-run ejecuta el pipeline real sobre casos de desarrollo: no es una
simulación de los pasos. Por defecto procesa los tres casos `case-dev0001..3`.
Para la validación sintética autocontenida utilice la suite anterior: construye
sus propios casos bajo `tests/_tmp/` y los elimina al finalizar.

```powershell
$CasesRoot = "../RUTA_EXPORTACION_DESARROLLO"
New-Item -ItemType Directory -Path runs/dev -Force
../.venv/Scripts/python.exe -B -m b0_drive run --mode dev --cases-root $CasesRoot --work-root runs/dev --freeze FREEZE.json
```

El congelado es opcional en desarrollo. Para un subconjunto puede añadirse
`--cases case-dev0001`; no hay opción CLI que cambie el conjunto de campaña.
El permiso usa exactamente `development_integration` y la autorización fija
solicitada. El piloto real conserva ese propósito en el informe interno,
pero denomina el propósito del envoltorio público
`development_integration_not_reserved_evaluation` (contrato de `core/`).

## Campaña congelada

Después de verificar y aprobar el congelado:

```powershell
$CasesRoot = "../RUTA_EXPORTACION_CAMPANA"
New-Item -ItemType Directory -Path runs/campaign -Force
../.venv/Scripts/python.exe -B -m b0_drive freeze verify --freeze FREEZE.json
../.venv/Scripts/python.exe -B -m b0_drive run --mode campaign --cases-root $CasesRoot --work-root runs/campaign --freeze FREEZE.json
```

Procesa exactamente `case-2001..case-2029`, con propósito `campaign_evaluation`,
alcance completo y autorización fija del investigador del 2026-11-16. Un
`--cases` explícito debe contener exactamente ese conjunto, sin duplicados.
El congelado se verifica antes de crear carpetas o escribir bitácora.
La suite permite únicamente por API Python un conjunto esperado sintético
privado (`_campaign_expected`); el CLI no lo expone.

## Salidas, fallos y reanudación

```text
WORK/
  convert/{inputs,permits,audit}/...
  jobs/<case>/
  pilot/<case>/
  k8s/<case>.json
  predictions/<case>.prediction.json
  driver_log.jsonl
  summary.json
  predictions_aggregate.json
```

Cada paso se ejecuta una vez como subproceso, con `sys.executable`, `-B`,
timeout de 1800 segundos y los controles originales del piloto. Un fallo no
impide ejecutar el siguiente caso. Código 124 indica timeout y 127 error al
iniciar el proceso. El CLI devuelve 2 para errores, casos fallidos o limpieza
pendiente; devuelve 0 si todo está completado u omitido por reanudación.

La bitácora registra caso, paso, estado, código y duración. Por privacidad,
`stderr_tail` conserva hasta las últimas 20 líneas **redactadas como SHA-256
por línea**, nunca stderr literal: este puede contener rutas o datos. Es una
decisión deliberada para satisfacer la prohibición de texto de datos.

El resumen no contiene relojes ni rutas. Un fallo tiene `status: failed` y
`failed_step`; si quedaron artefactos, también `needs_manual_cleanup: true`.
Así se conserva tanto el fallo como la obligación de limpieza. En reanudación,
los parciales pasan al estado `needs_manual_cleanup`. No se elimina ningún
artefacto parcial. Los conteos cuentan estados principales, no esa bandera.

```powershell
../.venv/Scripts/python.exe -B -m b0_drive run --mode campaign --cases-root $CasesRoot --work-root runs/campaign --freeze FREEZE.json --resume
```

Reutilizar los mismos argumentos originales. `--resume` omite predicciones
existentes sin revalidarlas y no reejecuta casos con artefactos parciales.
Tampoco reintenta casos ya registrados en la bitácora aunque el fallo no dejara
artefactos: quedan pendientes de intervención con `needs_manual_cleanup`.
Rechaza entradas ajenas al layout, enlaces simbólicos bajo el trabajo y cambios
de modo/congelado/conjunto respecto al resumen anterior. El resumen se vuelve
a escribir para reflejar la reanudación y la bitácora se amplía. El agregado
se crea una sola vez; si ya existe al reanudar, se conserva. No añadir o quitar
predicciones manualmente de un run con agregado existente.

El driver no abre archivos del caso: transmite su carpeta a los procesos.
No valida la corrección científica de una predicción ni accede a verdad de
referencia. El agregado informa casos faltantes y extra. La limpieza o una
nueva ejecución requiere intervención explícita en un directorio vacío.

## Pruebas

Comando oficial:

```powershell
../.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Todas las entradas son sintéticas, con tres servicios, paso de 15 s, ventanas
120/240 s (desarrollo) y 300/300 s (campaña), métricas, logs y eventos K8s.
No hay dobles en los pipelines extremo a extremo. Las pruebas crean todos los
temporales con `tempfile.mkdtemp(dir=tests/_tmp)`; el congelado alterado se
prueba sobre una copia exclusiva de su allowlist, sin tocar las fuentes reales.
