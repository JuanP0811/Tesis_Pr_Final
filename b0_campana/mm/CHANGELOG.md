# Changelog

## 1.1.0

* Integración de desempate por topología declarada y onset de métricas cpu/mem,
  para reducir empates que persistían en fallos de recursos/contenedor sin
  señal útil de trazas. `b0_mm` es el único baseline B0 oficial.
* T y D combinan mediante OR (`max`) los bits de trazas y topología; se
  conservan por separado T_trace/D_trace/T_topology/D_topology para auditoría,
  con los mismos pesos y topes. D de trazas se calcula antes de la combinación.
* Perfil onset literal: 3×MAD, dos muestras consecutivas, tres PRE y efecto
  simétrico mínimo 1/5 con MAD cero. Cambia el hash del perfil.
* Lectura opcional de parquet y manifest temporal con pyarrow, hashes de ambas
  entradas y degradación al cálculo anterior si no son utilizables.
  `onsets=None` o `{}` desactiva ambos aportes topológicos.
* 18 pruebas sintéticas nuevas; suite completa: 66 pruebas OK (48 iniciales).
  Se actualizan dos expectativas de versión y las comprobaciones heredadas
  de formato/integridad se aíslan dentro de mm. Detalles en el informe.

## 1.0.1

* Conversión de racionales con numerador/denominador como cadenas decimales
  de entero (incluidos enteros grandes), mediante `Fraction(int(num), int(den))`;
  redondeo a seis decimales, conservación de null y error `RATIONAL_INVALID`
  para pares inválidos. Validación compartida con trazas.
* Proyección numérica de `delta` en los hallazgos de métricas; cambia el hash
  del perfil por la incorporación de este campo, sin alterar reglas ni pesos.
* Batch procesa todos los casos, escribe los agregados y emite en stdout
  `counts`, `failed_cases` y `status`: `PARTIAL` con exit 2 si hay fallos,
  `OK` con exit 0 en caso contrario. Conserva códigos específicos sin rutas
  ni mensajes libres.
* Fixtures sintéticos con racionales en cadenas y regresiones de conversión,
  valores inválidos, salida de agente y batch con/sin fallos. Las pruebas
  originales usaban enteros y no detectaban la incompatibilidad con B0 real.

## 1.0.0

* Variante multimodal `b0_mm` con perfil único y hash canónico.
* Topología LF verificada contra perfil y manifest de cada caso.
* Reglas racionales TR-LAT y TR-ERR sobre spans del servidor destino.
* Componentes A/T/F/D con semántica original, elegibilidad y bandas sin desempate.
* Tipos de contenedor/recursos y tipos de red residuales.
* Diagnósticos auditables y salida estructurada mínima de agentes con evidencia
  proyectada sin texto libre; campos no verificables explícitamente null.
* CLI create-only, batch tolerante a casos inválidos y snapshots de freeze.
* Pruebas unittest sintéticas, comprobaciones de formato dev y de integridad
  de fuentes hermanas; documentación de límites y campos no verificados.
