# Changelog

## 1.1.0

- Un solo producto B0 (`b0`), con motor MM: flujo `drive → mm → official`.
- Retiradas las capas ejecutables de diagnóstico K8s y precedencia temporal; diagnose queda como `diagnose_lib` para funciones auxiliares.
- Resumen con `b0` y `ablation_reference` (métricas / métricas más Kubernetes), etiquetada como referencia, sin productos antiguos.
- Publicación oficial con identidad `b0`, manteniendo formato, create-only y archivos originales del motor; registros con marcador de módulo MM.
- Congelado de pipeline, biblioteca diagnose y MM, tres perfiles, una topología y tres archivos base; excluidos DTF y freezes retirados. Se conserva create-only para proteger el congelado histórico.
- Conservados fail-fast, exit 2, PARTIAL, ausencia de reintentos y conservación de artefactos.
- Pruebas simuladas actualizadas, exclusiones del congelado y cambios sobre copias temporales; integridad de paquetes protegidos antes/después.
- Documentadas reglas A/F/T/D, tipos, bandas sin desempate, alcance de ablación y falso positivo conocido de latencia sin modificar la regla.

## 1.0.0

- Añadido `b0_pipeline` con ejecución ordenada y fail-fast, CLI única y perfil canónico.
- Integrados diagnóstico K8s, DTF y MM (incluidas las trazas existentes) después del driver.
- Publicación create-only de `b0_mm` como B0 oficial; core, K8s y DTF permanecen como ablaciones.
- Congelado independiente de ejecuciones que compone el congelado base, fuentes, perfiles, topologías, reglas y procedencia.
- Resumen y registro deterministas, argumentos normalizados, entorno mínimo y hashes de streams de hijos.
- Suite unittest con pasos simulados, árboles temporales locales y comprobación de integridad de paquetes protegidos.
