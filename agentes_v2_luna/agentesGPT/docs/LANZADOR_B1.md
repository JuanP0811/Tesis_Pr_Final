# Lanzador B1 y aislamiento — v0.2.0

**Estado vigente:** el piloto real de Luna con ChatGPT está completado mediante
recuperación revisada del cierre MCP. Pasaron 47 pruebas locales, sondas MXC y el
recorrido MCP, usando exclusivamente `case-dev0001`. Resultado y limitaciones en
[`PILOTO_LUNA_CASE_DEV0001.md`](PILOTO_LUNA_CASE_DEV0001.md).
La política permite solo Luna y el hash de ese caso; no habilita campañas. Se
admiten tres auxiliares sin I/O directo además de las siete consultas B1.

Se corrigió el cierre: en ausencia de `mcp-closed.json`, el controlador exige cierre
del Job, ausencia de procesos del caso y coincidencia entre respuestas y auditoría.
Escribe su sello privado sin simular un cierre limpio. La corrección pasó pruebas
locales; no se hizo otra inferencia para verificarla.

## Registro histórico de la implementación inicial

Las secciones siguientes documentan la entrega original que inicialmente se dejó
sin ejecutar. El transporte MCP se adaptó después a stdio síncrono, el runtime
de sandbox ahora usa `.venv-native`, y los archivos escribibles del servidor están
en `private/mcp/`. Las afirmaciones siguientes sobre bloqueo o pruebas pendientes
corresponden a esa entrega histórica, no al estado vigente descrito arriba.

## Estado de esta entrega

Se escribió el código del siguiente paso. **No se ejecutó ninguna prueba, sonda,
preflight, comando Codex, diagnóstico ni solicitud a un modelo durante esta etapa.**
Tampoco se cambió la configuración global de Codex, el login, las credenciales ni
los permisos del sistema operativo. Se realizaron lecturas de referencia y cambios
de archivos únicamente dentro de `agentesGPT`.

El lanzador está deshabilitado mediante `config/codex-release.json`. La versión de
referencia es Codex CLI 0.167.2, observada en la etapa anterior; no se volvió a ejecutar
para comprobarla. No se deduce compatibilidad real de la versión declarada.

## Componentes implementados

`isolation.py` construye dos perfiles por caso con nombre ligado a la identidad de
la preparación. Ambos parten de denegar acceso al disco salvo excepciones explícitas,
incluidos los archivos mínimos que necesita el runtime. No extienden un perfil de
escritura amplia ni habilitan red para los comandos. Se exige el sandbox Windows
`mxc`, sin fallback automático a acceso completo o a `unelevated`.

- **Agente:** lectura del contexto, prompt y esquemas del caso. No tiene escritura
  en el caso, ni permisos concedidos sobre snapshot, auditoría o resultados privados.
- **Servidor:** lectura de los módulos, esquemas, snapshot y metadatos de esta
  ejecución; escritura únicamente de auditoría y marcadores de inicio/cierre. No
  recibe una autorización de lectura de toda la tesis ni acceso de red.

Los archivos mínimos de Windows/Python necesarios para arrancar son excepciones
adicionales a esas entradas. Deben inspeccionarse en la validación: la frase
“solo lee su carpeta” no describe literalmente todas las bibliotecas del runtime.

El servidor MCP no se lanza directamente con todos los permisos del usuario: el
comando preparado lo inicia mediante `codex sandbox` con su perfil propio. El
proceso de Codex conserva su conexión de autenticación/modelo; esta conexión es
distinta de la red de los comandos y del servidor.

## Controles del proceso Codex

La especificación utiliza `codex exec` sin shell intermediaria, con argumentos
estructurados y prompt por stdin. Se ignora la configuración de usuario para esta
ejecución, se mantienen las restricciones administradas aplicables y se exige
configuración estricta. Los controles incluyen:

- Autenticación forzada `chatgpt` y proveedor `openai`, sin fallback a API keys.
- Modelo seleccionado por la configuración de B1, sin sustitución automática.
- Desactivación declarada de shell, subagentes, apps, plugins, navegador,
  computer use, memoria, hooks y mecanismos de instalación de herramientas.
- Desactivación de búsquedas web, instrucciones de `AGENTS.md` y descubrimiento
  de skills ajenas al protocolo.
- Una única conexión MCP requerida con las siete herramientas B1.
- Una nueva sesión efímera, sin reanudación de otros diagnósticos.

Se agrega un marcador de frontera al directorio del agente. Los perfiles no
dependen únicamente de ese marcador: la lectura se restringe también por permisos.

Estas son configuraciones propuestas. Su aceptación por la versión instalada,
la ausencia efectiva de herramientas extra y la precedencia de capas administradas
deben comprobarse. Si un control no está soportado, el código está diseñado para
fallar, sin suprimirlo ni ampliar permisos para continuar.

## Supervisión y cierre

`process.py` crea un Windows Job Object con `KILL_ON_JOB_CLOSE`. Primero arranca un
host Python mínimo que espera una orden por stdin; solo después de asignarlo al Job
se envía la orden que inicia Codex. Esto evita arrancar el destino antes de que esté
asignado al Job. Los descendientes quedan sujetos al cierre del Job.

Se capturan stdout/stderr en archivos privados, se limita el tamaño de líneas y la
salida acumulada, y se interrumpe el árbol si vence el plazo o el parser rechaza un
evento. No se terminan procesos globales buscando nombres. La interacción entre el
Job, MXC y los procesos descendientes aún no está validada en este equipo.

`events.py` distingue eventos JSONL del diagnóstico JSON final. Rechaza eventos de
herramientas fuera del contrato, solicitudes a otros servidores MCP, nuevas sesiones,
sustituciones de modelo notificadas y formatos desconocidos. Registra el uso que
Codex realmente notifique. Un evento de acción no autorizada se detecta después de
que el cliente lo emite: esta vigilancia no reemplaza el bloqueo preventivo del
catálogo y del sistema operativo.

El modelo efectivo permanece sin confirmar si no aparece en los eventos. El consumo
de suscripción y el costo adicional siguen siendo desconocidos si el cliente no los
expone: no se convierten tokens a precios de API.

## Evidencia de sesión y finalización

En modo `serve --guarded`, el servidor registra su lista de herramientas y la
identidad de la ejecución en `private/mcp/mcp-ready.json`. Al cerrar, registra el hash
de la auditoría en `private/mcp/mcp-closed.json`. El lanzador exige ambos marcadores,
fin exitoso de Codex, evento final y salida JSON antes de invocar el finalizador.

El finalizador revalida citas, procedencia y esquema como antes. Para aceptar una
salida `codex_subscription`, comprueba además la política de habilitación, identidad
del caso/lanzador, cierre MCP, hashes de eventos/auditoría/salida y versión de Codex.
Los resultados manuales siguen etiquetados como no verificados.

Cada carpeta admite un solo intento. Los errores dejan un registro privado y no
generan abstenciones artificiales, reintentos con otro modelo o un resultado aceptado.
Un error de formato o incompatibilidad requiere revisar la implementación y preparar
otra ejecución; no se relajan automáticamente los contratos.

## Comandos añadidos: todavía no ejecutados

Los siguientes comandos están documentados para una etapa futura. No son resultados
de verificación. Se ejecutan desde `Tesis/` con el entorno virtual del proyecto.

### Preparación de archivos, sin ejecutar Codex

Se necesita preparar una ejecución nueva porque cambió el código y, por tanto, sus
hashes. No reutilizar las carpetas de prueba de la etapa anterior.

```powershell
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py prepare agentes/fixtures_reales/case-dev0001 --out agentes/agentesGPT/prepared/case-0001-v02 --case-id case-0001
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py stage-launch agentes/agentesGPT/prepared/case-0001-v02
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py isolation-status agentes/agentesGPT/prepared/case-0001-v02
```

`stage-launch` localiza el binario nativo `codex.exe` y calcula su hash, sin
ejecutarlo. Si no puede localizarlo inequívocamente, acepta `--codex-exe` con su
ruta explícita. No ejecuta el shim `.ps1`/`.cmd` ni inicia sesión. Guarda la orden
propuesta, los perfiles y el esquema de generación en `private/launcher`.

### Verificación que requiere autorización posterior

```powershell
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py verify-isolation agentes/agentesGPT/prepared/case-0001-v02
```

Este comando **sí ejecutará pruebas locales**, aunque no usa un modelo. Se dejó
implementado y no se invocó. Coloca un archivo señuelo no sensible, verifica lecturas
permitidas/denegadas y escritura por perfil, y utiliza un listener local controlado
para comprobar que el sandbox bloquea conexiones locales. No lee Ground Truth ni
el contenido de claves reales. Un archivo ausente no cuenta como lectura bloqueada.

El informe solo acredita esas sondas, si se ejecutan y pasan; no certifica aislamiento
absoluto, cobertura completa del disco o la ausencia de herramientas nativas extra.
Un informe falla o caduca sin desbloquear el modelo. La sonda debe revisarse frente
al comportamiento real de MXC, incluidos errores que puedan ocultar una ruta.

### Ejecución con modelo, todavía bloqueada

```powershell
agentes/agentesGPT/.venv/Scripts/python.exe -B agentes/agentesGPT/bootstrap.py run agentes/agentesGPT/prepared/case-0001-v02 --allow-model-request
```

El comando existe, pero actualmente se rechaza antes de iniciar procesos. Para
habilitarlo en una etapa posterior deben completarse las validaciones y aprobarse
la política de versión: pruebas de código, probes del SO, catálogo efectivo de
herramientas y compatibilidad de la configuración/salida. **No basta con cambiar
manualmente `model_execution_enabled` a true:** el código también exige estado
aprobado y catálogo verificado. Esa política es una decisión del controlador
confiable, no una garantía criptográfica contra el operador local.

Después de una aprobación se prepararán nuevos casos ligados al hash de la política
aprobada. `run` exige además un informe de sondas reciente, verifica la versión
exacta de Codex y el login ChatGPT, y registra el intento. No solicita credenciales,
no altera las existentes y no vuelve a intentar el caso automáticamente.

## Pruebas preparadas, no ejecutadas

`tests/test_launcher_contracts.py` añade casos para el bloqueo de habilitación,
variables de entorno, perfiles separados, serialización de argumentos, eventos,
consumo y ejecución incompleta. No se ejecutó ese archivo ni la suite anterior.
No se realizó compilación, smoke, importación de comprobación ni prueba de sandbox.

La suite anterior debe repetirse cuando el usuario lo autorice. El informe histórico
de 21 pruebas corresponde exclusivamente a la entrega inicial, no a v0.2.0.

## Referencias consultadas

- [Permisos de Codex y ámbitos de aplicación](https://learn.chatgpt.com/docs/permissions).
- [Sandbox de Windows y MXC](https://learn.chatgpt.com/docs/windows/windows-sandbox).
- [Ejecución no interactiva y eventos JSONL](https://learn.chatgpt.com/docs/non-interactive-mode).
- [Opciones de configuración](https://learn.chatgpt.com/docs/config-file/config-reference).
- [Comandos y helper de sandbox](https://learn.chatgpt.com/docs/developer-commands).
