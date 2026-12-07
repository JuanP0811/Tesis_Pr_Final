# Infraestructura del Clúster Kubernetes (Online Boutique + Observabilidad + Chaos Mesh)

Esta carpeta contiene los manifiestos exactos, valores de Helm, parches de inyección/restauración y topología extraída utilizados para levantar el entorno experimental en Kubernetes (`docker-desktop`) junto con el código fuente y manifiestos base de [`../microservices-demo/`](../microservices-demo/).

## Componentes del clúster

| Componente | Namespace | Versión / Chart (ver [`estado-helm.txt`](estado-helm.txt)) | Archivo de configuración |
|---|---|---|---|
| **Online Boutique** (instrumentado con trazas) | `online-boutique` | `v0.10.4` ([`digests-imagenes.txt`](digests-imagenes.txt)) | [`ob-v0.10.4-con-trazas.yaml`](ob-v0.10.4-con-trazas.yaml) y [`../microservices-demo/`](../microservices-demo/) |
| **Prometheus (`kube-prometheus-stack`)** | `monitoring` | `92.21.1` (`v0.94.2`) | [`values-prometheus.yaml`](values-prometheus.yaml) |
| **Grafana Loki** | `monitoring` | `21.0.0` (`3.7.9`) | [`values-loki.yaml`](values-loki.yaml) |
| **Grafana Alloy** (recolector de logs) | `monitoring` | `1.15.0` (`v1.21.3`) | [`values-alloy.yaml`](values-alloy.yaml) |
| **Jaeger** (trazas distribuidas) | `monitoring` | All-in-One v2 | [`jaeger-v2.yaml`](jaeger-v2.yaml) |
| **Chaos Mesh** (inyección de fallos) | `chaos-mesh` | `2.8.7` | [`values-chaos.yaml`](values-chaos.yaml) |

---

## Cómo levantar el clúster desde cero

Con Kubernetes activo en Docker Desktop (`kubectl config use-context docker-desktop`):

```powershell
# 1. Crear namespaces
kubectl create namespace online-boutique
kubectl create namespace monitoring
kubectl create namespace chaos-mesh

# 2. Agregar repositorios de Helm
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo add chaos-mesh https://charts.chaos-mesh.org
helm repo update

# 3. Instalar stack de observabilidad (Prometheus, Loki, Alloy y Jaeger)
helm upgrade --install kps prometheus-community/kube-prometheus-stack `
  -n monitoring -f .\infra\values-prometheus.yaml --version 92.21.1

helm upgrade --install loki grafana/loki `
  -n monitoring -f .\infra\values-loki.yaml --version 21.0.0

helm upgrade --install alloy grafana/alloy `
  -n monitoring -f .\infra\values-alloy.yaml --version 1.15.0

kubectl apply -n monitoring -f .\infra\jaeger-v2.yaml

# 4. Instalar Chaos Mesh (ajustado para Docker Desktop / containerd)
helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh `
  -n chaos-mesh -f .\infra\values-chaos.yaml --version 2.8.7

# 5. Desplegar Online Boutique v0.10.4 instrumentado con trazas hacia Jaeger
kubectl apply -n online-boutique -f .\infra\ob-v0.10.4-con-trazas.yaml
```

## Exponer endpoints locales para `exportador` y `ejecutor_campana`

En terminales separadas (o en segundo plano), abrir los `port-forward` que consumen `rca_exporter` y `ejecutor_campana`:

```powershell
kubectl -n monitoring port-forward svc/kps-kube-prometheus-stack-prometheus 9090:9090
kubectl -n monitoring port-forward svc/loki 3100:3100
kubectl -n monitoring port-forward svc/jaeger-query 16686:16686
```
