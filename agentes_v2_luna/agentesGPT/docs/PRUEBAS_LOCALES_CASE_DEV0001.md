# Pruebas locales autorizadas — case-dev0001

Fecha: 14 de noviembre de 2026. Entrada única de datos:
`C:\Users\JPbau\Documents\Ultimo Semestre\Tesis\agentes\fixtures_reales\case-dev0001`.
Se utilizó el alias neutral `case-0001`. No se cargaron otros casos, Ground Truth,
resultados de campañas previas ni servicios de observabilidad en vivo. Las copias
temporales de integridad y las carpetas de reintento provienen del mismo caso.

## Resultado

- **39 pruebas de código aprobadas**, con el servidor MCP final, en 16.92 segundos.
- **14 comprobaciones MXC aprobadas:** siete por perfil (agente y servidor).
- Catálogo MCP real: siete herramientas previstas, sin herramientas adicionales.
- Recorrido MCP dentro del sandbox: siete consultas válidas y una consulta inválida
  rechazada por intentar añadir un parámetro de archivo.
- Cinco registros observacionales entregados y auditados.
- Cierre MCP y hash de auditoría comprobados antes de generar los artefactos.
- Salida estructurada validada contra el contrato común Evidence Package.
- **Cero solicitudes a modelos.** No se llamó a Luna, Terra, Gemini ni a otro LLM.

La salida final es una **abstención guionada de prueba**, no un diagnóstico de Luna:
`execution_kind=offline_sandbox_wiring_test`, `model_verified=null`, `usage=null`,
`diagnostic_quality_evaluated=false`. Se seleccionan cero evidencias para atribución
causal, aunque se conservan cinco registros en la auditoría privada.

## Evidencias guardadas

Carpeta de la comprobación final:
`agentes/agentesGPT/local-validation/case-dev0001-validated/`.

- `private/launcher/isolation-report.json`: resultados de los dos perfiles.
- `private/launcher/sandbox-smoke-report.json`: herramientas y consulta inválida.
- `private/mcp/tool-audit.jsonl`: consultas y registros realmente devueltos.
- `private/mcp/mcp-ready.json` y `mcp-closed.json`: identidad, catálogo y cierre.
- `artifacts/diagnosis.json`, `evidence-package.json`, `execution.json` y `completed.json`.

El informe JUnit completo está en
`agentes/agentesGPT/local-tests-case-dev0001-final.xml`.

SHA-256 del manifiesto original:
`c60783f84c3f2ee69ef7d0807b06a0f21080df8f3a10f8735ffef088defdf663`.
Las capturas originales no se modificaron. Se verificaron sus hashes al preparar
cada ejecución mediante el adaptador de integridad existente.

## Correcciones realizadas a partir de fallos reales

1. **Windows Job Object:** pywin32 312 requiere un string en el parámetro de nombre;
   se utiliza nombre vacío. Se comprobó captura de stdout/stderr y que el timeout
   termina también un proceso descendiente.
2. **Selección de Codex:** había un ejecutable standalone 0.154.0 junto al npm 0.167.2.
   Se evita seleccionar una versión antigua por precedencia de PATH y se prefiere
   la instalación cuya metadata coincide con la versión configurada.
3. **Flags del helper:** `--strict-config` se conserva para `codex exec`; el helper
   `codex sandbox` no lo admite. El helper mantiene perfil explícito, requisitos
   administrados y comprobaciones empíricas de permisos.
4. **Python Store:** el intérprete Store no arrancó dentro de MXC. Se creó un entorno
   convencional separado `.venv-native` con Python 3.12 y el mismo lock. No se cambió
   la instalación anterior ni se concedió lectura a AppData entero.
5. **Creación de archivos de auditoría:** el servidor necesita un directorio escribible
   para crear sus archivos. Ese permiso se limita a `private/mcp`, sin autorizar
   escritura sobre el snapshot, la identidad o el resto de `private`.
6. **Importación de la dependencia:** el importador normal intentaba enumerar la
   carpeta padre `agentes`, que está denegada. Se carga `agent_runtime` desde su
   ruta de paquete exacta, sin dar lectura a los demás casos y resultados.
7. **Sockets internos de asyncio:** el bucle de eventos de Windows se bloqueaba al
   crear su comunicación interna bajo la política sin red. Se confirmó con una
   sonda acotada y se reemplazó el servidor por stdio síncrono. Se usan los tipos y
   versiones del SDK MCP oficial, con un cliente SDK real para comprobar el diálogo.
   El servidor no necesita abrir conexiones ni habilitar acceso a localhost.
8. **Errores de verificación:** los fallos se registran como informe rechazado y con
   código de salida no exitoso, sin confundir stdout vacío con aprobación.

Las carpetas de intentos anteriores se conservan como evidencia de diagnóstico de
estas incompatibilidades. No son ejecuciones de otros incidentes.

## Alcance de las comprobaciones de aislamiento

Para ambos perfiles se verificó lectura del contexto autorizado, denegación de un
archivo señuelo privado y del README fuera del caso, permisos diferenciados de
lectura del snapshot, escritura diferenciada de auditoría, denegación de escritura
en la carpeta del agente y bloqueo de conexión a un listener local controlado.

Esto acredita esas operaciones concretas, no una prueba exhaustiva de todas las
rutas, mecanismos de salida o condiciones del sistema. El catálogo comprobado es
el del **servidor MCP**, no el catálogo completo del agente Codex con todas sus
herramientas nativas. Los informes mantienen explícitamente
`native_tool_catalog_verified=false` y `model_access_verified=false`.

## Entorno y reproducción

Para reproducir el entorno convencional sin cambiar el anterior:

```powershell
py -3.12 -m venv agentes/agentesGPT/.venv-native
agentes/agentesGPT/.venv-native/Scripts/python.exe -B -m pip install -r agentes/agentesGPT/requirements.windows-py313.lock.txt
```

El lock conserva ese nombre histórico, pero sus versiones también se instalaron
y comprobaron con Python 3.12. Codex nativo comprobado: 0.167.2, procedente de npm.

Comandos de prueba ejecutados (usar una carpeta nueva al reproducir):

```powershell
agentes/agentesGPT/.venv-native/Scripts/python.exe -B -m pytest -c agentes/agentesGPT/pyproject.toml agentes/agentesGPT/tests -q
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py prepare agentes/fixtures_reales/case-dev0001 --out agentes/agentesGPT/local-validation/case-dev0001-validated --case-id case-0001
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py stage-launch agentes/agentesGPT/local-validation/case-dev0001-validated
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py verify-isolation agentes/agentesGPT/local-validation/case-dev0001-validated
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py smoke-sandbox agentes/agentesGPT/local-validation/case-dev0001-validated
```

`smoke-sandbox` es exclusivamente una prueba técnica: no invoca `codex exec`, no
usa un agente oculto para razonar y no convierte la abstención guionada en evidencia
de calidad causal. El servidor recibe únicamente el caso preparado.

## Lo que sigue pendiente

La ejecución con modelo continúa bloqueada. Falta verificar el catálogo y la
configuración efectivos del agente Codex, comprobar acceso a Luna mediante la
suscripción, y autorizar un piloto de diagnóstico. La calidad causal, la exactitud
del servicio/fallo, el uso de tokens por un modelo y el costo de suscripción no se
evaluaron en estas pruebas.
