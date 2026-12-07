### Métricas
- Por servicio y por pod, agregados de la ventana PRE y de la ventana POST (n, mínimo, máximo,
  media y último valor) de: cpu_cores, cpu_vs_limit, memory_bytes, memory_vs_limit, restarts,
  last_terminated_reason, last_exit_code y waiting_state, junto con los límites de recursos del
  pod. Se marca el pod más reciente; puede haber pods anteriores del mismo servicio.
- No contiene tasas de solicitudes, latencias, errores de solicitudes ni tráfico o pérdidas de
  red: una falla que solo altere la red o la latencia no deja huella en esta fuente.
