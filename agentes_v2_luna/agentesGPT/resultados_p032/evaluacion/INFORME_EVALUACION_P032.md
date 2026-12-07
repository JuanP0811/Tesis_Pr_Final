# Evaluación de la campaña p1-0.3.2: B1 frente a P1 en RCAEval (36 casos × 3 repeticiones)

**Fecha:** 2026-12-03.

**Autorización:** el usuario autorizó ese mismo día abrir la verdad del holdout
(`reps_egt_rcaeval/_privado/case_registry_24_holdout.json`) y la EGT v1.0
(`resultados_egt_12_casos/evaluator_private/`). La EGT se verificó contra su manifiesto: 12/12.

**Reglas:** las de `docs/PREREGISTRO_P032_RCAEVAL.md`. Un rechazo del finalizador cuenta como fallo. La métrica
principal es la proporción sobre todas las corridas. El intervalo de confianza del 95 % de la diferencia se
calcula por bootstrap: se remuestrean casos, con sus 3 repeticiones juntas, en 10 000 réplicas con la semilla
20261203.

**Código:** `analisis/evaluar_p032.py`, que reutiliza sin cambios las métricas de los cuadernos anteriores y
`egt_matching.py` (sha `dc399c60…`).

**Archivos de esta carpeta:**
- `por_corrida_holdout.csv` y `por_corrida_egt12.csv`: una fila por corrida;
- `citas_egt12.csv`;
- `errores_p1_trazabilidad.csv`;
- `tablas.txt`: todas las tablas;
- las figuras en PNG.

## 1. Resultado principal: localización del servicio raíz

| Conjunto | Métrica | B1 | P1 | Diferencia P1−B1 [IC95] |
|---|---|---|---|---|
| Holdout (72 corridas por método) | Top-1 | **0,958** | 0,667 | −0,292 [−0,444; −0,139] |
| | Top-3 | 0,972 | 0,903 | −0,069 [−0,139; 0,000] |
| | MRR | 0,965 | 0,775 | −0,190 [−0,292; −0,090] |
| EGT12 (36 corridas por método) | Top-1 | **0,889** | 0,694 | −0,194 [−0,333; −0,083] |
| | Top-3 | 0,944 | 0,972 | +0,028 [−0,056; 0,111] |
| Los 36 casos (108 corridas por método) | Top-1 | **0,935** | 0,676 | −0,259 [−0,370; −0,157] |
| | Top-3 | 0,963 | 0,926 | −0,037 [−0,093; 0,019] |

Por repetición, en el holdout, Top-1 fue:
- B1: 0,917 / 0,958 / 1,000;
- P1: 0,625 / 0,708 / 0,667.

La diferencia es estable entre repeticiones.

**Lectura:**
- B1 identifica el servicio raíz en primer lugar mucho más a menudo que P1. La diferencia en Top-1 es grande y
  su intervalo no incluye el cero en ningún conjunto.
- En Top-3 los métodos quedan prácticamente empatados: P1 suele tener el servicio correcto en el ranking, pero
  no en primer lugar.

![Top-k](topk.png)

## 2. Dónde falla P1: en el correlacionador, no en los especialistas

P1 falla sobre todo en **currencyservice**, con un Top-1 de 0,333 frente a 1,000 de B1. En 15 de 24 corridas
del holdout pone primero a **checkoutservice**, que es quien llama a currencyservice. Con productcatalogservice
elige a veces a recommendationservice, que es otro llamador.

En los **28 errores Top-1** de P1 entre las corridas aceptadas:
- **el servicio verdadero estaba en el pool de hallazgos en los 28 casos**. Casi siempre lo propuso el
  especialista de métricas y a menudo también el de trazas, directamente o como contraparte de llamada;
- el correlacionador lo **aceptó** como alternativa en `source_assessment`, pero lo dejó en 2.º o 3.º lugar;
- solo en 1 corrida (case-0028, r1) rechazó todas sus entradas; en otras 2 rechazó la de trazas y aceptó la de
  métricas.

Los especialistas sí encuentran la causa. El cuello de botella está en cómo el correlacionador integra y ordena
los hallazgos: tiende a elegir al llamador que muestra el síntoma.

Esto coincide con el diagnóstico de versiones anteriores (`diagnostico-degradacion-p1`). Es un resultado de la
arquitectura, no un defecto de infraestructura.

![Estabilidad por caso](estabilidad_holdout.png)

## 3. Calidad de la evidencia

**Holdout** (corridas aceptadas):

| | B1 | P1 |
|---|---|---|
| Cita alguna evidencia del servicio verdadero | 0,986 | 0,773 |
| Pertinencia en los aciertos | 0,745 | 0,805 |
| Precisión de la evidencia (citas sobre el servicio verdadero) | 0,735 | 0,595 |
| Interpretaciones directas | 0,912 | 0,997 |
| Citas promedio | 5,4 | 5,8 |

**EGT12** (evidencias del primer sospechoso; un rechazo cuenta como 0):

| | B1 | P1 | Diferencia [IC95] |
|---|---|---|---|
| Evidence Precision estricta | 0,735 | 0,675 | −0,061 [−0,157; 0,048] |
| Evidence Precision (solo citas con pareja) | 0,819 | 0,886 | +0,055 [−0,047; 0,174] |
| Línea base al azar | 0,703 | 0,703 | |
| Evidence Recall | 0,686 | 0,571 | −0,115 [−0,272; 0,042] |
| Groundedness | 0,944 | 0,972 | +0,028 [−0,056; 0,111] |

En la calidad de la evidencia frente a la EGT, **no hay diferencias significativas** entre los métodos. La
evidencia de P1 es igual de pertinente cuando empareja, pero P1 cita más señales sin pareja (35 frente a 15) y
cubre menos anotaciones Required.

## 4. Tipo de falla (holdout)

| | B1 | P1 |
|---|---|---|
| Corridas que emiten un tipo distinto de `unknown` | 28 | 8 |
| Tipo correcto | 22 | 7 |

B1 se arriesga más con el tipo de falla y acierta en el 79 % de las veces que lo emite. P1 casi siempre responde
`unknown`. Ningún método se abstuvo.

## 5. Costo (mediana por corrida aceptada)

| | B1 | P1 | Proporción |
|---|---|---|---|
| Tokens de entrada | 234 106 | 676 941 | 2,9 veces |
| Llamadas a herramientas | 48,5 | 98 | 2,0 veces |
| Segundos | 98 | 418 | 4,3 veces |

![Costo](costo.png)

## 6. Recorte de salida de Codex (exploratorio)

| | B1 | P1 |
|---|---|---|
| Tokens omitidos por corrida (mediana) | 23 805 | 27 334, sumados en 4 sesiones |
| Top-1 con un recorte menor o igual a la mediana | 1,000 | 0,745 |
| Top-1 con un recorte mayor que la mediana | 0,942 | 0,700 |
| Correlación punto-biserial con Top-1 | −0,16 | −0,11 |

Por corrida, los dos métodos pierden una cantidad parecida. B1 la pierde en una sola sesión; P1 la reparte entre
sus especialistas.

La relación con el acierto es débil en ambos métodos y **no explica la diferencia entre ellos**: B1 acierta
casi siempre incluso con recortes grandes. Esto respalda que el recorte, medido y declarado, no sesga la
comparación.

![Recorte](recorte_codex.png)

## 7. Comparación con p1-0.3.1 (exploratoria: una repetición, otro código)

| | p1-0.3.1 B1 | p1-0.3.1 P1 | p1-0.3.2 B1 | p1-0.3.2 P1 |
|---|---|---|---|---|
| Top-1 en el holdout | 0,375 | 0,375 | 0,958 | 0,667 |
| Top-3 en el holdout | 0,792 | 0,917 | 0,972 | 0,903 |
| Top-1 en EGT12 | 0,583 | 0,417 | 0,889 | 0,694 |
| Precisión estricta en EGT12 | 0,529 | 0,571 | 0,735 | 0,675 |
| Recall en EGT12 | 0,375 | 0,375 | 0,686 | 0,571 |

Los arreglos de p1-0.3.2 mejoraron mucho a los dos métodos. Los principales fueron:
- las trazas con perspectivas cliente y servidor (D1);
- la paginación sin pérdida (D2);
- las fichas de fuente correctas (C1 y C2);
- el mismo criterio común para todos (C5).

Antes, los dos fallaban en currencyservice por spans cliente que las herramientas no dejaban ver. Ese defecto
ocultaba la diferencia entre arquitecturas. Con las fuentes completas, B1 aprovecha la información casi por
completo y P1 queda limitado por su paso de correlación.

Esta comparación no es causal: cambiaron varias cosas a la vez y p1-0.3.1 tuvo una sola repetición.

## 8. Validez y limitaciones

- **Infraestructura y fuentes:**
  - el código congelado no cambió durante la campaña;
  - los prompts son idénticos en todas las corridas;
  - no hubo registros con error ni truncados por el servidor;
  - los 2 fallos de infraestructura se resolvieron al reintentarlos.

  El detalle está en `docs/AUDITORIA_PRECONGELAMIENTO.md` y en la auditoría de la campaña.
- **Fallos de calidad:** 11, todos del modelo.
  - P1: 7, por la regla de una interpretación por cita.
  - B1: 3 por esa misma regla y 1 por citar una evidencia no entregada.
  - Cuentan como fallo.
- **Uso previo de los casos:** B0 y la campaña p1-0.3.1 ya los habían usado. Los arreglos se dedujeron
  auditando el código y las fuentes, no los resultados por caso, pero los autores conocían los resultados
  agregados anteriores.
- **Alcance del dataset:**
  - 3 servicios raíz y 4 tipos de falla;
  - sin Kubernetes;
  - un solo modelo (gpt-6-luna, razonamiento high).

  Generalizar a otros sistemas o modelos requiere más campañas, por ejemplo los 29 casos propios recolectados
  de nuevo.
- **Agrupación de las repeticiones:** las 3 repeticiones de un caso no son independientes. Por eso el intervalo
  remuestrea casos y no corridas.
