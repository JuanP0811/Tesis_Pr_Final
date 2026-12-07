"""Constantes publicas del exportador (listas de la especificacion)."""

EXPORTER_NAME = "rca-exporter"
EXPORTER_VERSION = "0.3.1"

DEFAULT_NAMESPACE = "online-boutique"
DEFAULT_KUBE_CONTEXT = "docker-desktop"

DEFAULT_CANDIDATES = (
    "adservice",
    "cartservice",
    "checkoutservice",
    "currencyservice",
    "emailservice",
    "frontend",
    "paymentservice",
    "productcatalogservice",
    "recommendationservice",
    "shippingservice",
)

# Nunca son candidatos, aunque se pasen por linea de comandos.
ALWAYS_EXCLUDED = ("loadgenerator", "redis-cart", "jaeger")

# Servicios que emiten spans segun la especificacion.
TRACE_EMITTERS = (
    "frontend",
    "checkoutservice",
    "currencyservice",
    "emailservice",
    "paymentservice",
    "productcatalogservice",
    "recommendationservice",
)
# Servicios que NO emiten spans: sus trazas propias son "unavailable".
TRACE_NON_EMITTERS = ("shippingservice", "cartservice", "adservice")

# Arista declarada en la topologia pero no desplegada (regla fija).
UNDEPLOYED_EDGE = ("frontend", "shoppingassistantservice")
UNDEPLOYED_EDGE_STATUS = "declarada, no desplegada"

OUTPUT_FILES = (
    "metrics.json",
    "logs.jsonl",
    "traces_agg.json",
    "k8s_state.json",
    "ip_to_service.json",
    "missing_signals.json",
)
MANIFEST_FILE = "manifest.json"

PHASE_PRE = "PRE"
PHASE_POST = "POST"
