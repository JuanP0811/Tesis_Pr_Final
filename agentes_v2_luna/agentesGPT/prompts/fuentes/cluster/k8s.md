### Kubernetes
- Una fotografía tomada al exportar, posterior a las ventanas: pods, estado de cada contenedor,
  última terminación (motivo y código de salida), contador de reinicios acumulado y eventos
  agrupados con su conteo, primera y última aparición y hasta 3 mensajes de ejemplo. No es el
  estado histórico del incidente.
- El contador de reinicios acumulado no dice en qué ventana ocurrieron; la última aparición de
  los eventos sí permite situarlos en el tiempo. Un pod listo y sin eventos no prueba que el
  servicio estuviera sano durante las ventanas.
