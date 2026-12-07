# Changelog

## 1.0.0 — K8S-RULES-1.0.0

- Primera capa autónoma K1–K5, agregada por servicio y con perfil identificable por SHA-256.
- Carga exclusiva de `metrics.json` y `k8s_state.json`, validación y hashes de bytes originales.
- Tratamiento de estado heredado, disponibilidad máxima entre pods y eventos solo corroborativos.
- Exclusión de ruido Normal y kinds fuera de la lista blanca; sin mensajes ni nombres de eventos.
- CLI JSON determinista, creación exclusiva y proyección pura de flags F sin ranking B0.
- Pruebas sintéticas con unittest, inspección de fuentes A6 y documentación del contrato.
