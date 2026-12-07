# B1 con Codex — arquitectura v0.2.0

Implementación nueva dentro de `Tesis/agentes/agentesGPT`. Reutiliza en lectura el
adaptador de casos y las consultas de `../agent_runtime`; no utiliza su proveedor
HTTP, su bucle de agentes ni una API key de Google. No se modificó el paquete anterior.

**Estado actual:** un piloto real de B1 con Luna solicitado mediante suscripción
ChatGPT completó el diagnóstico de `case-dev0001`: `currencyservice / oom_killed`,
siete evidencias verificadas. La finalización necesitó recuperación revisada del
cierre MCP, sin repetir la inferencia. Los eventos no informan la identidad efectiva
del modelo; se conserva `model_verified=null`. Pasaron 47 pruebas locales, 14 sondas
MXC y el recorrido de las siete herramientas MCP. La habilitación está limitada al
modelo y hash de este caso. (Histórico: la campaña de 29 casos se ejecutó después, el 15-nov-2026, con
las políticas habilitadas para campaña; ver `docs/CAMPANA.md`.)

Se aprobó una política explícita de siete consultas observacionales y tres
auxiliares sin I/O directo. El ejecutor no anuncia APIs nativas anidadas.
Evidencia y límites en [`docs/VERIFICACION_CATALOGO_CODEX.md`](docs/VERIFICACION_CATALOGO_CODEX.md).
El resultado, consumo, recuperación y evaluación de incertidumbre están en
[`docs/PILOTO_LUNA_CASE_DEV0001.md`](docs/PILOTO_LUNA_CASE_DEV0001.md).

Resultados y alcance en [`docs/PRUEBAS_LOCALES_CASE_DEV0001.md`](docs/PRUEBAS_LOCALES_CASE_DEV0001.md).
El diseño del lanzador está en [`docs/LANZADOR_B1.md`](docs/LANZADOR_B1.md).

## Arquitectura

Un controlador Python prepara un caso congelado. Un único agente Codex B1 podrá
consultar las cuatro fuentes a través del servidor MCP. El controlador validará
la respuesta y construirá el paquete común de evidencias con procedencia comprobada.

Componentes:

| Archivo | Responsabilidad |
| --- | --- |
| `src/rca_gpt/case.py` | Configuración, integridad, proyección del caso y preparación privada |
| `src/rca_gpt/legacy.py` | Adaptador al backend observacional existente; sin bucle LLM |
| `src/rca_gpt/tools.py` | Siete capacidades B1, límites y auditoría privada por sesión |
| `src/rca_gpt/mcp_server.py` | Transporte MCP oficial por stdio; sin recursos de archivos |
| `src/rca_gpt/finalize.py` | Validación de citas y construcción del Evidence Package |
| `src/rca_gpt/codex_plan.py` | Especificación de conexión y condiciones pendientes del lanzamiento |
| `src/rca_gpt/isolation.py` | Generación de perfiles separados y sondas futuras de aislamiento |
| `src/rca_gpt/launcher.py` | Autenticación ChatGPT, lanzamiento explícito y aceptación del resultado |
| `src/rca_gpt/events.py` | Eventos, uso notificado y rechazo de capacidades no autorizadas |
| `src/rca_gpt/process.py` | Windows Job Object, timeout y cierre del árbol de procesos |
| `schemas/` | Contrato diagnóstico local y copia exacta del contrato de evidencias recibido |
| `prompts/b1.md` | Instrucciones de un solo agente; abstención y contraste causal |

La justificación de decisiones y los límites de aislamiento están en
[`docs/ARQUITECTURA_B1.md`](docs/ARQUITECTURA_B1.md).

## Entorno reproducible

Comandos desde `C:\Users\JPbau\Documents\Ultimo Semestre\Tesis` en PowerShell.
Se creó un entorno exclusivo en `agentes/agentesGPT/.venv`, con Python 3.13.14,
MCP 1.30.0, jsonschema 4.26.0 y pytest 9.2.0. La instalación requiere internet;
los comandos de prueba posteriores no consultan modelos ni backends de observabilidad.

```powershell
python -m venv agentes/agentesGPT/.venv
agentes/agentesGPT/.venv/Scripts/python.exe -B -m pip install -r agentes/agentesGPT/requirements.windows-py313.lock.txt
```

El paquete usa `src/`. `bootstrap.py` permite ejecutarlo sin instalación editable
y sin establecer `PYTHONPATH`. Para otro sistema operativo, instalar el proyecto
con `pip install "./agentes/agentesGPT[test]"` en su entorno propio; el lock incluye
dependencias específicas de Windows. No se carga el `.env` de la tesis ni se cambian
las credenciales o la configuración global de Codex.

## Pruebas

Se ejecutaron las pruebas locales autorizadas: 47 aprobadas. Para el sandbox se
usa un entorno nuevo `.venv-native` basado en Python convencional 3.12; el entorno
anterior `.venv` de Python Store queda conservado. Se instaló el mismo lock de
dependencias, sin actualizar paquetes globales ni modificar la configuración de Codex.

```powershell
agentes/agentesGPT/.venv-native/Scripts/python.exe -B -m pytest -c agentes/agentesGPT/pyproject.toml agentes/agentesGPT/tests -q
```

La suite bloquea DNS y conexiones de red del proceso de pruebas. También realiza
una conexión MCP real entre procesos mediante stdio, sin modelos. El servidor hijo
no contiene clientes HTTP, llamadas LLM ni consultas de red: opera sobre el snapshot.
Esto no es una certificación de aislamiento de un futuro proceso Codex.

## Preparar un caso

```powershell
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py prepare agentes/fixtures_reales/case-dev0001 --out agentes/agentesGPT/prepared/case-0001 --case-id case-0001
agentes/agentesGPT/.venv-native/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py plan agentes/agentesGPT/prepared/case-0001
```

`plan` no lanza ni autoriza Codex. Devuelve `launch_enabled=false`, el alcance de la
política y los controles exigidos en cada ejecución. `--model gpt-6.1-terra` permite
preparar la segunda condición, pero la política actual bloquea su ejecución;
el valor predeterminado es `gpt-6-luna`. Preparar no verifica acceso al modelo.

Cada ejecución tiene:

```text
case-0001/
  agent/       contexto neutral, prompt y esquemas autorizados
  private/     snapshot completo de observaciones B1, identidad y auditoría
  artifacts/   salidas construidas por el controlador
```

El manifiesto original no se copia. Se exige un ID opaco explícito, se usa una
etiqueta fija del dataset y se eliminan las ventanas privadas duplicadas en Kubernetes.
Las ventanas públicas conservan sus límites como intervalos de observación, sin
identificarlos como tiempos de inyección. La preparación rechaza marcadores conocidos
de control experimental; no demuestra ausencia de toda fuga semántica.

Una ejecución preparada no se sobrescribe ni se reanuda. Para una repetición,
usar otra carpeta de salida. Los hashes del backend y de los activos permiten
rechazar cambios desde la preparación. Las preparaciones de v0.1.0 no se pueden
usar con el código modificado: deben prepararse casos nuevos en otras carpetas,
sin alterar los resultados anteriores.

## Recorrido de prueba sobre el caso real congelado

```powershell
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py smoke agentes/fixtures_reales/case-dev0001 --out agentes/agentesGPT/smoke-output/otra-prueba --case-id case-0001
```

En la versión inicial se ejecutó una prueba en `smoke-output/case-0001-final`: siete llamadas, cinco registros
observacionales entregados y una abstención guionada. La salida declara
`execution_kind=offline_wiring_test`, `model_verified=null`, `usage=null` y
`diagnostic_quality_evaluated=false`. No es un diagnóstico obtenido con Luna.

El resultado genera:

- `diagnosis.json`: ranking/abstención, explicación causal, interpretaciones y limitaciones.
- `evidence-package.json`: contrato `1.0.0-rc.1`, con procedencia y disponibilidad verificadas.
- `execution.json`: identidad, estado, llamadas y campos de uso todavía desconocidos.
- `completed.json`: marcador de finalización; una salida sin él se considera incompleta.

Los registros crudos permanecen en la auditoría privada, incluidos los no seleccionados.
Al seleccionar evidencia, el paquete conserva los valores observados en un resumen
JSON determinista y mantiene comparaciones/procedencia sin permitir que el modelo
los reescriba. Un JSON válido y citas existentes no demuestran acierto causal.

## Servidor y finalización

El lanzador conecta `serve` exclusivamente como servidor stdio del caso.
No abrirlo como servicio de red ni conectarlo a una sesión con acceso total a la tesis.

```powershell
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py serve agentes/agentesGPT/prepared/case-0001
```

Este comando espera mensajes MCP en stdin. Solo se inicia una sesión por carpeta;
una segunda apertura se rechaza para impedir mezcla de auditorías.

Para validar una respuesta capturada por un controlador de prueba:

```powershell
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py finalize agentes/agentesGPT/prepared/case-0001 --diagnosis RUTA_DE_LA_RESPUESTA_JSON
```

La finalización manual queda etiquetada `external_unverified`; no acredita modelo,
consumo ni aislamiento. Las citas deben estar en la auditoría del mismo caso/sesión.
Se debe detener el servidor antes de finalizar; esta versión no coordina automáticamente
el ciclo de vida de procesos externos. Las pruebas cierran la sesión antes de finalizar.
No se realizan reintentos automáticos con un modelo ni se inventa un diagnóstico
si la validación falla.

El lanzador utiliza `serve --guarded` y verifica catálogo y cierre. Si Codex termina
el transporte sin marcador limpio, exige un sello privado del controlador tras
cerrar el Job, comprobar procesos y correlacionar respuestas con la auditoría.
El piloto original se recuperó mediante revisión explícita; el nuevo cierre
automático solo se ha probado localmente. La finalización manual continúa siendo
`external_unverified`.

## Documentación de los mecanismos de integración

- [Codex no interactivo y salidas estructuradas](https://learn.chatgpt.com/docs/non-interactive-mode).
- [MCP en Codex](https://learn.chatgpt.com/docs/extend/mcp).
- [Perfiles de permisos y sus ámbitos](https://learn.chatgpt.com/docs/permissions).
- [Implementaciones del sandbox de Windows](https://learn.chatgpt.com/docs/windows/windows-sandbox).
- [Autenticación mediante suscripción ChatGPT](https://learn.chatgpt.com/docs/auth).
- [SDK oficial MCP para Python](https://github.com/modelcontextprotocol/python-sdk).

La verificación de esta entrega está registrada en [`docs/VERIFICACION.md`](docs/VERIFICACION.md).
La validación local más reciente y las correcciones están en
[`docs/PRUEBAS_LOCALES_CASE_DEV0001.md`](docs/PRUEBAS_LOCALES_CASE_DEV0001.md).
