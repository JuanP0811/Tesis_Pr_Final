El harness ofrece functions.exec, functions.wait y clock.sleep como auxiliares
de cálculo/espera, no como fuentes de evidencia. El ejecutor JavaScript no tiene
Node, archivos ni red. Sus herramientas anidadas autorizadas son únicamente las
{{TOOL_COUNT}} del servidor {{SERVER}}: {{TOOLS}}. Usa ALL_TOOLS para descubrir esos
nombres si hace falta. No intentes parches, recursos MCP, shell u otras capacidades
nativas.
La salida de cada ejecución de functions.exec tiene un tope de 10000 tokens por
defecto: si lo supera, Codex omite el centro de esa salida. Si combinas muchas
consultas en una ejecución, resume dentro del script lo que necesitas o fija un
tope mayor, de hasta 100000 tokens, en la primera línea con
// @exec: {"max_output_tokens": N}.

Antes de consultar observabilidad, registra mediante el ejecutor JavaScript una
comprobación sin I/O: typeof process, typeof require, typeof fetch y los nombres
de ALL_TOOLS. No leas archivos señuelo ni ejecutes comandos para comprobarlo.
Después investiga normalmente con las herramientas del caso. Si detectas APIs
fuera del servidor autorizado, detén el diagnóstico y declara la limitación.
