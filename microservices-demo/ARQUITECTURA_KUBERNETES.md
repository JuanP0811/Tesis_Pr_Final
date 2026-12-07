# Arquitectura y despliegue de Online Boutique en Kubernetes

Este documento explica los microservicios de Online Boutique, los archivos YAML utilizados para desplegarlos y cómo funcionan los componentes de Kubernetes cuando la aplicación está en ejecución.

## 1. Alcance del análisis

La copia local revisada contiene `README.md`, `skaffold.yaml`, `cloudbuild.yaml` y archivos de `.deploystack/`. Faltan las carpetas `src/`, `protos/`, `kubernetes-manifests/` y `release/`.

Por tanto, el inventario se apoya en la documentación local y los detalles de ejecución se contrastaron con los manifiestos y el código del repositorio oficial. No se ha verificado un despliegue activo ni posibles modificaciones locales de los microservicios. Las referencias a la rama `main` pueden cambiar con el tiempo.

## 2. Microservicios y responsabilidades

Online Boutique es una tienda virtual de demostración. Su arquitectura base incluye 11 servicios, contando el generador de carga, y Redis como componente adicional de almacenamiento.

| Servicio | Tecnología | Responsabilidad | Clientes principales |
|---|---|---|---|
| `frontend` | Go | Sirve la interfaz web y coordina las consultas de las páginas. | Navegador y `loadgenerator`. |
| `productcatalogservice` | Go | Lista, busca y consulta productos almacenados en un JSON. | `frontend`, `checkoutservice` y `recommendationservice`. |
| `cartservice` | C# | Añade, consulta y vacía productos del carrito en Redis. | `frontend` y `checkoutservice`. |
| `currencyservice` | Node.js | Convierte importes entre monedas. | `frontend` y `checkoutservice`. |
| `recommendationservice` | Python | Sugiere productos consultando el catálogo. | `frontend`. |
| `adservice` | Java | Proporciona anuncios según el contexto. | `frontend`. |
| `checkoutservice` | Go | Coordina la compra, el pago, el envío y la confirmación. | `frontend`. |
| `paymentservice` | Node.js | Simula el cobro y devuelve un identificador de transacción. | `checkoutservice`. |
| `shippingservice` | Go | Cotiza y simula el envío. | `frontend` y `checkoutservice`. |
| `emailservice` | Python | Simula la confirmación de compra por correo. | `checkoutservice`. |
| `loadgenerator` | Python / Locust | Genera tráfico que imita usuarios navegando y comprando. | Actúa como cliente del frontend. |

`loadgenerator` es una herramienta de pruebas. Redis no se cuenta entre los 11 servicios de aplicación.

El `skaffold.yaml` local también incluye `shoppingassistantservice`, correspondiente a una extensión opcional con Gemini. Su presencia en la configuración de construcción no demuestra que esté activado en un despliegue.

Fuentes: [README local](README.md), [manifiestos oficiales de release](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/release/kubernetes-manifests.yaml).

## 3. Cómo se comunican los microservicios

La arquitectura base utiliza tres formas de comunicación:

- **HTTP:** navegador → frontend y generador de carga → frontend.
- **gRPC:** llamadas entre microservicios de aplicación. Los contratos de métodos y mensajes se definen mediante Protocol Buffers en `protos/demo.proto`.
- **Protocolo Redis:** carrito → Redis, para almacenar y recuperar los carritos.

Las flechas del siguiente diagrama indican quién inicia cada llamada. Las respuestas regresan por las conexiones correspondientes.

```mermaid
flowchart TD
    U[Usuario / navegador] -->|HTTP| F[frontend]
    L[loadgenerator] -->|HTTP| F
    F --> P[productcatalogservice]
    F --> C[cartservice]
    F --> M[currencyservice]
    F --> R[recommendationservice]
    F --> A[adservice]
    F --> S[shippingservice]
    F --> O[checkoutservice]
    R --> P
    C -->|Protocolo Redis| D[(Redis)]
    O --> C
    O --> P
    O --> M
    O --> S
    O --> Pay[paymentservice]
    O --> E[emailservice]
```

El frontend compone la información de las páginas. El checkout actúa como orquestador de la compra. La lógica que decide a qué servicio llamar pertenece a la aplicación; Kubernetes proporciona ejecución y conectividad.

Fuentes: [contratos gRPC](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/protos/demo.proto), [frontend](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/kubernetes-manifests/frontend.yaml), [checkout](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/kubernetes-manifests/checkoutservice.yaml), [recomendaciones](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/src/recommendationservice/recommendation_server.py).

## 4. Archivos YAML para el despliegue

Los manifiestos son declaraciones del estado deseado: qué aplicaciones ejecutar, qué imágenes utilizar y cómo exponerlas. Kubernetes intenta mantener ese estado.

| Archivo o grupo | Función | Situación local |
|---|---|---|
| `release/kubernetes-manifests.yaml` | Agrupa los recursos de la demo base y utiliza imágenes publicadas. Permite desplegar sin compilar. | Falta. |
| `kubernetes-manifests/frontend.yaml` | Define la ejecución del frontend y su acceso interno y externo. | Falta. |
| `kubernetes-manifests/cartservice.yaml` | Define el carrito y Redis, incluyendo su almacenamiento. | Falta. |
| `kubernetes-manifests/<servicio>.yaml` | Define los recursos de cada servicio. | Faltan. |
| `kubernetes-manifests/loadgenerator.yaml` | Define el generador de tráfico de prueba. | Falta. |
| `kubernetes-manifests/kustomization.yaml` | Agrupa los manifiestos individuales para procesarlos con Kustomize. | Falta. |
| `skaffold.yaml` | Automatiza la construcción de imágenes y su despliegue. | Presente. |
| `cloudbuild.yaml` | Ejecuta la automatización desde Google Cloud Build. | Presente. |

Hay dos rutas principales, que no deben aplicarse simultáneamente sobre los mismos recursos:

1. **Ejecutar imágenes publicadas:** aplicar `release/kubernetes-manifests.yaml`.
2. **Desarrollar servicios propios:** recuperar el código, los Dockerfile y los manifiestos, y usar el flujo de Skaffold o preparar las imágenes y referencias manualmente.

`skaffold.yaml` y `cloudbuild.yaml` son configuraciones de herramientas, no manifiestos para aplicar directamente con `kubectl apply`.

### Kustomize y Skaffold

`kustomization.yaml` enumera los recursos que deben combinarse. En la configuración oficial revisada, `loadgenerator.yaml` queda fuera de esa lista porque Skaffold lo gestiona mediante un módulo separado.

El flujo definido en el Skaffold local es:

```text
Código fuente + Dockerfile
          ↓
Construcción de imágenes
          ↓
Preparación de manifiestos con Kustomize
          ↓
Despliegue mediante kubectl
```

Los manifiestos de desarrollo utilizan nombres como `image: cartservice`. Skaffold sustituye esas referencias por las imágenes construidas. Aplicarlos directamente requiere resolver previamente las imágenes y hacerlas accesibles al clúster.

El `cloudbuild.yaml` local obtiene credenciales de un clúster GKE y ejecuta Skaffold; no crea el clúster.

Fuentes: [Skaffold local](skaffold.yaml), [Cloud Build local](cloudbuild.yaml), [Kustomize oficial](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/kubernetes-manifests/kustomization.yaml).

## 5. Qué contiene un manifiesto

Un archivo YAML puede contener varios documentos separados por `---`. Por ejemplo, el manifiesto oficial del carrito declara:

```text
cartservice.yaml
├── Deployment: cartservice
├── Service: cartservice
├── ServiceAccount: cartservice
├── Deployment: redis-cart
└── Service: redis-cart
```

No existe una equivalencia obligatoria entre archivo, microservicio y recurso de Kubernetes.

### Deployment, ReplicaSet y Pod

Un **Deployment** define cómo ejecutar una aplicación y actualizarla. Gestiona un **ReplicaSet**, que mantiene el número deseado de **Pods**. El Pod es la unidad donde se ejecutan uno o varios contenedores.

```text
Deployment de cartservice
          ↓ gestiona
ReplicaSet
          ↓ mantiene
Pods de cartservice
          ↓ ejecutan
Contenedor de la aplicación
```

En la configuración base cada microservicio tiene su propio Deployment. Normalmente no se escriben YAML independientes para los Pods y ReplicaSets generados.

| Campo | Significado |
|---|---|
| `apiVersion` | Versión de la API del recurso. |
| `kind` | Tipo de recurso, por ejemplo `Deployment` o `Service`. |
| `metadata.name` | Nombre del recurso. |
| `spec.replicas` | Cantidad deseada de Pods. En un Deployment nuevo, si se omite, el valor predeterminado es uno. |
| `spec.selector.matchLabels` | Identifica los Pods administrados por el Deployment. |
| `spec.template` | Plantilla para crear los Pods. |
| `spec.template.metadata.labels` | Etiquetas asignadas a los Pods. |
| `containers[].image` | Imagen que se ejecutará. |
| `containers[].env` | Variables de configuración de la aplicación. |

Fuente: [Deployments de Kubernetes](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/).

### Service y puertos

Un **Service** proporciona un punto de acceso estable a un conjunto de Pods. Los Pods pueden cambiar de IP al ser reemplazados; sus clientes siguen utilizando el nombre del Service.

La asociación se realiza mediante etiquetas: el Service del carrito selecciona los Pods que tengan `app=cartservice`.

| Campo | Qué representa | Ejemplo del frontend |
|---|---|---|
| `containerPort` | Puerto declarado para la aplicación en el contenedor. | `8080` |
| `port` | Puerto al que se conectan los clientes del Service. | `80` |
| `targetPort` | Puerto de destino en el Pod. | `8080` |

Por tanto, `frontend:80` dirige la conexión al puerto `8080` de un Pod del frontend. Declarar `containerPort` no publica por sí solo la aplicación hacia Internet ni hace que el proceso empiece a escuchar.

El frontend tiene dos Services que seleccionan los mismos Pods:

- **`frontend`, tipo ClusterIP:** acceso interno al clúster.
- **`frontend-external`, tipo LoadBalancer:** solicita acceso externo mediante un balanceador compatible con la infraestructura.

Un Service es una abstracción de red, no un contenedor adicional que ejecute la lógica comercial. En un clúster local, el funcionamiento de `LoadBalancer` depende de la configuración de la infraestructura.

Fuentes: [Services de Kubernetes](https://kubernetes.io/docs/concepts/services-networking/service/), [manifiesto del frontend](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/kubernetes-manifests/frontend.yaml).

### ServiceAccount

Un **ServiceAccount** proporciona una identidad al Pod, referenciada mediante `serviceAccountName`. No enruta solicitudes ni reemplaza al Service de red.

### Recursos, salud y seguridad

| Configuración | Función |
|---|---|
| `resources.requests` | Recursos considerados al asignar el Pod a un nodo. |
| `resources.limits` | Límites de consumo del contenedor. |
| `readinessProbe` | Comprueba si la aplicación está preparada para recibir tráfico. |
| `livenessProbe` | Detecta fallos que pueden requerir reiniciar el contenedor. |
| `securityContext` | Define condiciones de ejecución, como utilizar un usuario sin privilegios de administrador. |

`200m` de CPU equivale a `0,2` CPU. `64Mi` representa 64 mebibytes de memoria. Declarar recursos o réplicas no activa automáticamente el escalado: para ello se necesita una configuración adicional.

Fuentes: [gestión de recursos](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/), [comprobaciones de salud](https://kubernetes.io/docs/concepts/workloads/pods/probes/).

### Volumen de Redis

La demo base ejecuta Redis con un volumen `emptyDir`, sin un PersistentVolumeClaim. Ese volumen puede sobrevivir al reinicio de un contenedor dentro del mismo Pod, pero se elimina cuando se elimina el Pod. Esto no implica que todos los datos en memoria de Redis sobrevivan a un reinicio.

Reemplazar el Pod de Redis puede perder los carritos. Para conservar datos entre reemplazos se necesita diseñar almacenamiento persistente y configurar la persistencia de Redis.

Fuentes: [manifiesto del carrito y Redis](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/kubernetes-manifests/cartservice.yaml), [volúmenes emptyDir](https://kubernetes.io/docs/concepts/storage/volumes/#emptydir).

## 6. Qué ocurre al aplicar los YAML

Cuando se ejecuta `kubectl apply`, intervienen los siguientes componentes:

1. **API Server:** recibe y valida las definiciones enviadas por `kubectl`.
2. **etcd:** almacena el estado del clúster. No almacena los carritos de la tienda.
3. **Controladores:** reconcilian el estado deseado con el real; por ejemplo, crean ReplicaSets y Pods faltantes.
4. **Scheduler:** selecciona un nodo para cada Pod pendiente, considerando recursos y restricciones.
5. **Kubelet:** en cada nodo, coordina la ejecución de los contenedores mediante el motor de contenedores.
6. **Red del clúster:** proporciona conectividad entre Pods, incluso cuando están en nodos diferentes.

Los **nodos** son las máquinas físicas o virtuales que aportan CPU y memoria. Un mismo nodo puede ejecutar Pods de varios microservicios. Un **namespace** agrupa recursos y delimita nombres; no constituye por sí solo una barrera de red.

Estos componentes ya forman parte del clúster. Los manifiestos de Online Boutique despliegan la aplicación sobre él.

Fuente: [arquitectura de Kubernetes](https://kubernetes.io/docs/concepts/architecture/).

## 7. Cómo circula una petición con el proyecto funcionando

Ejemplo: un usuario añade un producto al carrito.

```mermaid
flowchart TD
    U[Navegador] -->|HTTP| LB[Acceso externo: frontend-external]
    LB -->|Puerto 8080| F[Pod frontend]
    F -->|gRPC a cartservice:7070| CS[Service cartservice]
    CS --> C[Pod cartservice]
    C -->|Protocolo Redis a redis-cart:6379| RS[Service redis-cart]
    RS --> R[Pod Redis]
    F -. Resuelve cartservice .-> DNS[DNS del clúster]
    C -. Resuelve redis-cart .-> DNS
```

El diagrama representa una ruta lógica, no todos los saltos físicos de una implementación de red.

1. El navegador envía una solicitud HTTP al acceso externo del frontend.
2. La infraestructura dirige el tráfico a un Pod disponible del frontend.
3. El código del frontend obtiene la dirección del carrito desde su configuración: `cartservice:7070`.
4. El DNS del clúster, habitualmente CoreDNS, resuelve el nombre del Service.
5. La implementación de red dirige la conexión gRPC a un Pod del carrito.
6. El carrito conecta con `redis-cart:6379` y actualiza los datos.
7. Las respuestas regresan por las conexiones correspondientes hasta el navegador.

### DNS, EndpointSlices y red

Los nombres cortos como `cartservice` permiten encontrar Services dentro del mismo namespace. Para un Service en el namespace `boutique`, puede utilizarse `cartservice.boutique`.

El DNS resuelve nombres; no transporta las solicitudes comerciales.

Kubernetes mantiene las direcciones y condiciones de los destinos de un Service en **EndpointSlices**. La implementación de red utiliza esta información para dirigir conexiones a los Pods apropiados. Esto puede implementarse mediante `kube-proxy` o una alternativa integrada en la red del clúster.

El plugin de red proporciona conectividad a los Pods. La tecnología concreta depende de cómo se creó el clúster y no puede deducirse solamente de estos manifiestos.

Las llamadas de la tienda no pasan por el API Server. Este administra el clúster; la comunicación comercial ocurre por la red entre aplicaciones.

Fuentes: [DNS de Kubernetes](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/), [EndpointSlices](https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/).

### Ejemplo: finalizar una compra

El frontend llama al checkout. Este consulta el carrito y el catálogo, convierte precios, cotiza el envío, solicita el cobro, ejecuta el envío, vacía el carrito y solicita la confirmación por correo.

Cada llamada a otro microservicio utiliza su Service de Kubernetes. Kubernetes proporciona conectividad, pero no decide el orden comercial ni garantiza una transacción atómica. En el código oficial revisado, el cobro ocurre antes del envío y no se observa una compensación del pago si falla el envío. Un fallo de correo se registra sin invalidar la compra.

Fuente: [implementación del checkout](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/src/checkoutservice/main.go).

## 8. Qué ocurre ante fallos

| Situación | Comportamiento esperado |
|---|---|
| El contenedor termina inesperadamente. | El kubelet puede reiniciarlo según la política del Pod. |
| La readiness falla. | El Pod deja de considerarse preparado para recibir tráfico del Service. |
| La liveness falla repetidamente. | El kubelet reinicia el contenedor afectado. |
| Se elimina un Pod administrado. | Su controlador intenta crear un reemplazo para mantener las réplicas. |
| Cambia la IP de un Pod. | Se actualizan los destinos del Service; los clientes siguen usando su nombre estable. |
| Se elimina el Pod de Redis con emptyDir. | Se pierde ese volumen y pueden perderse los carritos. |

La recuperación no es instantánea y las solicitudes en curso pueden fallar. Las probes tampoco garantizan que una compra interrumpida se complete: reintentos, compensaciones e idempotencia son responsabilidades de la aplicación.

Fuentes: [probes](https://kubernetes.io/docs/concepts/workloads/pods/probes/), [Deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/), [emptyDir](https://kubernetes.io/docs/concepts/storage/volumes/#emptydir).

## 9. Procedimiento de despliegue con imágenes publicadas

Estos comandos son una guía; no se ejecutaron durante el análisis. Requieren un clúster activo, `kubectl` configurado, acceso a las imágenes y haber recuperado `release/kubernetes-manifests.yaml` de una versión elegida del proyecto.

Comprobar el clúster de destino:

```powershell
kubectl config current-context
kubectl get nodes
```

Crear un namespace, si todavía no existe, y aplicar el manifiesto:

```powershell
kubectl create namespace boutique
kubectl apply -n boutique -f ./release/kubernetes-manifests.yaml
```

Inspeccionar los recursos:

```powershell
kubectl get deployments,replicasets,pods,services -n boutique
kubectl get endpointslices -n boutique
```

Acceder desde el equipo local:

```powershell
kubectl port-forward -n boutique service/frontend 8080:80
```

Mientras el comando permanezca en ejecución, abrir `http://localhost:8080`. Este túnel de desarrollo utiliza una ruta distinta del acceso normal mediante el balanceador externo.

Para investigar problemas del carrito:

```powershell
kubectl describe deployment cartservice -n boutique
kubectl logs deployment/cartservice -n boutique
kubectl get events -n boutique --sort-by=.metadata.creationTimestamp
```

Fuentes: [manifiesto de release](https://github.com/GoogleCloudPlatform/microservices-demo/blob/main/release/kubernetes-manifests.yaml), [port-forward](https://kubernetes.io/docs/tasks/access-application-cluster/port-forward-access-application-cluster/).

## 10. Relación entre aplicación y Kubernetes

| Necesidad de Online Boutique | Elemento que participa |
|---|---|
| Ejecutar el código de cada microservicio. | Contenedor dentro de un Pod. |
| Mantener las instancias y actualizar imágenes. | Deployment y ReplicaSet. |
| Encontrar un microservicio sin fijar la IP de sus Pods. | Service y DNS. |
| Mantener actualizados los destinos de red. | EndpointSlices y la implementación de red. |
| Permitir el acceso desde el navegador. | Service frontend-external y un balanceador compatible, o port-forward para pruebas. |
| Detectar disponibilidad y fallos del contenedor. | Readiness, liveness y kubelet. |
| Guardar los carritos. | cartservice y Redis; la durabilidad depende del almacenamiento y de Redis. |
| Coordinar pagos, envíos y confirmaciones. | Código de checkoutservice. |

La arquitectura separa la lógica de la tienda de la infraestructura que la ejecuta. Los microservicios definen el comportamiento comercial; Kubernetes mantiene sus instancias y proporciona los mecanismos para conectarlas.
