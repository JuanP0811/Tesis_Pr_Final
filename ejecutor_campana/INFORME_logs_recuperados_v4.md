# Informe — logs recuperados v4 (corrección de pods reemplazados)

Ejecutado por mí (no OpenCode), tras verificar el código entregado: 276
tests OK en `ejecutor_campana/` y 84 OK en `exportador/` (ambos confirmados
independientemente, no autoinformados), revisión línea por línea de
`historical_selector`/`discover_pods`/`validate_log_counts` y de los tests
nuevos, incluido uno que reproduce exactamente la cifra real de 2308 líneas
de `case-2002` y otro que demuestra que la validación independiente detecta
el defecto original si se reintroduce deliberadamente. `--dry-run` probado
primero contra los 29 casos reales.

## Defecto corregido (recordatorio)

`historical_selector` dependía de `k8s_state.json["pods"]`, una foto tomada
al exportar. Un pod reemplazado durante la ventana (nueva ReplicaSet) no
aparece en esa foto; sus líneas, que sí están en Loki, se perdían en
silencio. Confirmado en vivo contra Loki (ver turno anterior): en
`case-2002`, el pod viejo de `currencyservice`
(`currencyservice-68c965b747-gwhdp`, otra ReplicaSet) tenía **2308
líneas** completamente ausentes de `export_propios_v3`.

**Corrección:** el descubrimiento de qué pods cubrir ya no usa la foto de
Kubernetes — consulta Loki directamente en la ventana exacta de cada caso
(`{namespace, container="server"}`, sin filtrar por pod), agrupa los
nombres de pod descubiertos y los asigna a cada servicio candidato por
coincidencia **completa y anclada** (`^<servicio>-[a-z0-9]+-[a-z0-9]{5}$`),
nunca por prefijo. Además, se añadió una **validación obligatoria e
independiente**: una segunda consulta amplia a Loki, con su propia lógica
de asignación (no reutiliza `historical_selector` ni los pods ya
descubiertos), compara los conteos por servicio y fase contra lo que
realmente quedó escrito en `logs.jsonl`; cualquier discrepancia no
explicada por la deduplicación hace fallar la recuperación de ese caso.

## Resultado

**29/29 casos regenerados desde `export_propios_v2` en
`C:\rca_runs\export_propios_v4\`, con `todos_hashes_ok: true` y la
validación independiente de Loki pasando en los 29** (ningún caso lanzó el
`ValueError` de discrepancia). `export_propios_v2` permanece intacto
(confirmado: `logs.jsonl` de `case-2001` sigue en 0 bytes con el hash de
archivo vacío). `export_propios_v3` no se tocó.

### Las 7 líneas afectadas por el defecto original (6 de la tarea + 1 encontrada por mí), antes y después

| Caso | Servicio | PRE en v3 (con el defecto) | PRE en v4 (corregido) | Líneas recuperadas |
|---|---|---:|---:|---:|
| case-2002 | currencyservice | 0 | 2307 | +2307 |
| case-2004 | currencyservice | 0 | 2291 | +2291 |
| case-2009 | checkoutservice | 0 | 96 | +96 |
| case-2011 | productcatalogservice | 0 | 0 | +0 (confirmado por la validación: el pod viejo tampoco logueó nada en esa ventana — no había dato que perder) |
| case-2013 | checkoutservice | 0 | 108 | +108 |
| case-2014 | checkoutservice | 0 | 96 | +96 |
| case-2016 | currencyservice | 0 | 2439 | +2439 |

`case-2011` es la confirmación de que la validación funciona en ambos
sentidos: no solo detecta datos perdidos (los otros 6), sino que **no
inventa** líneas donde genuinamente no las hay.

### Tabla completa de los 29 casos (v4)

| Caso | Líneas PRE | Líneas POST | Servicios sin streams | sha256 manifest.json |
|---|---:|---:|---|---|
| case-2001 | 7875 | 7188 | productcatalogservice | `4810f0bc5111e2f246bd79367e89d4c0f6f6844ffd37f878eafa55cf06d69214` |
| case-2002 | 7238 | 3412 | productcatalogservice | `7d640074f6dc354c58aa580b1893c7e745ec7949b0dac98e73fc45e1a38a199f` |
| case-2003 | 7666 | 7147 | productcatalogservice | `a7fdceb8412a0e48ec71caee8a3c4f476881d8fb24742c4ba5c6c08354d77681` |
| case-2004 | 6989 | 3166 | productcatalogservice | `3ce684a8df66bca5d6502cd89e47f6bb78855d3c36e51eb8b8ff446e8e548147` |
| case-2005 | 8274 | 7395 | productcatalogservice | `44cb0209b0d55c17a3ba406da574ecaa6855fe7241b14c28104646be578fde5b` |
| case-2006 | 7759 | 7177 | productcatalogservice | `f119ae7de57bb844de9acefda334cc91d44654677840380c538804b7a7600ece` |
| case-2007 | 7776 | 7448 | productcatalogservice | `226687c7034592633be6cfc722721c6d3a9fbafd03ac983a8ed313985327070e` |
| case-2008 | 7264 | 7492 | productcatalogservice | `e78d12a48094bc3836beab63a285bfe449b39d7848a3944712a90b1b03a95ce2` |
| case-2009 | 7867 | 7425 | productcatalogservice | `9bc52f40106d4269634f48e2dcfe7d8bbca7181b8bc384a9f0553bd49a0d28b0` |
| case-2010 | 7318 | 7649 | productcatalogservice | `a3743703aeddb0814e55c57a65c1ccc6b575055fde2441aac2730be34e418a4c` |
| case-2011 | 7848 | 6644 | *(ninguno)* | `d57c09de2020d68b93b5174abd55272ef3bc3ddbcc27ca3f1a42d93a67f82fd0` |
| case-2012 | 7606 | 7549 | productcatalogservice | `c50acb745328bded94d2eaf73d774fa39a70236157982f23d4d7ec689108bf2c` |
| case-2013 | 7920 | 7807 | productcatalogservice | `de2c50c3a3249d37c6092a26fd3835cb5743b6a84e0dd1884b6cc878ce4eefd5` |
| case-2014 | 7575 | 7746 | productcatalogservice | `c1356ddc8e76281c2eae1b03f8dc89d4003c7c3044d0f988681138112b6024a6` |
| case-2015 | 7343 | 7608 | productcatalogservice | `4672dff23b8b6f94bbd601257bfdc2a6302114551c633559ea40a82c6593907d` |
| case-2016 | 7698 | 3585 | productcatalogservice | `4af86c5a02fa4926fb9df648af61e88717debf99e1da822ac09892d9e0338333` |
| case-2017 | 7824 | 7595 | productcatalogservice | `5141a62205eb60585d7a8e6c3dc0080d7e2470af47d6c5e6cc9af0a6b8c19467` |
| case-2018 | 7727 | 7646 | productcatalogservice | `a7ec523b714f68fff87196501d887241ead5f5f1c260bfb71215386080b90e26` |
| case-2019 | 7675 | 4629 | productcatalogservice | `f1de18b1649d6034b7c84b600102f18824338cd066388a2b9a9ada11d014d1a7` |
| case-2020 | 7593 | 5662 | productcatalogservice | `5f80b13b4326283221651c7e05e755f50acba3757ff46ffc885dda46414bb9d9` |
| case-2021 | 7668 | 7199 | productcatalogservice | `85e6f654493d4bdb0003af57f0a3fd6d15676641328ef69c0c3254996af49514` |
| case-2022 | 7275 | 6991 | productcatalogservice | `95be9821399d1eeb5c9f1b44247605d12dadbd37fc3c1ce3c7abd632154e8b8a` |
| case-2023 | 7778 | 7141 | productcatalogservice | `481b7f6c490146d186bcb7d90916cba6a5af7479fac6004dd73fcc4a48c4217d` |
| case-2024 | 7714 | 6499 | productcatalogservice | `80527bb81f01eff398fff0fd44e855a0cab8dfa8fb0927d3d262a92bdf38acca` |
| case-2025 | 8016 | 5548 | productcatalogservice | `764ec6b001951331455db0dc6ed7d3c35d19a36968c0f5b006d38227ad54c414` |
| case-2026 | 7694 | 5005 | productcatalogservice | `85e0498c4cbaade067dd8d8703df97e17dda49a7518e0e0ff67014b26afd59f7` |
| case-2027 | 7770 | 7100 | productcatalogservice | `ef4d4c2906f26c6dcaa7f098f3ef316062ea91c106b86fb8b89420c9bc0b77e5` |
| case-2028 | 7858 | 7284 | productcatalogservice | `c19c6b8cfaa658e7a7ab545670197328d9abfd488d13448304a3049cf81927e8` |
| case-2029 | 7769 | 6604 | productcatalogservice | `0fe046591455fb081f37e9cd63c47614b13559b464a436b4c1f58b103cdc21e0` |

Totales: **222 377 líneas en PRE (+7337 respecto de `export_propios_v3`),
191 341 en POST** (prácticamente igual que v3; la diferencia estaba
concentrada en PRE, como predice el defecto). `productcatalogservice`
sigue `missing` en 28/29 — confirmado que no es el defecto corregido aquí,
sino la ausencia real de logueo por petición de ese servicio (ya
documentado en el informe de `export_propios_v3`).

## Resultado del punto 3 (validación obligatoria contra Loki)

**29/29 casos pasaron la validación independiente sin lanzar
`ValueError`.** Mecanismo: segunda consulta amplia a Loki por
`{namespace, container="server"}` en la ventana exacta, agrupación propia
(no reutiliza `historical_selector` ni sus pods descubiertos) por
coincidencia anclada al Deployment, comparación contra el `logs.jsonl`
realmente escrito en disco, candidato por candidato y fase por fase,
incluidos los ceros. Verificado con un test que reintroduce deliberadamente
el defecto original (elimina el pod viejo de los candidatos) y confirma
que la validación lo atrapa con el mensaje exacto
`sampleapi PRE: export=0, Loki=2308`, replicando la magnitud real de
`case-2002`.

## Verificación de alcance (hecha por mí)

- **Diff por caso, los 29:** en ninguno cambió un archivo fuera de
  `{logs.jsonl, metrics.json, missing_signals.json, manifest.json}`
  respecto de `export_propios_v2`.
- **`export_propios_v2` intacto**, confirmado byte a byte.
- **`export_propios_v3` no se tocó** (ni se leyó para generar v4; v4 se
  generó siempre desde v2).
- **`C:\rca_runs\export_propios_v4\`:** 29 directorios, ninguno adicional.
- Nota operativa: la primera corrida completa de los 29 se cortó por un
  timeout de terminal de 120 s tras completar 28/29 casos limpiamente (sin
  corrupción: cada caso se escribe atómicamente antes de pasar al
  siguiente). Se completó `case-2029` con una llamada directa a
  `plan_case`/`recover_case`, con el mismo resultado que hubiera dado la
  ejecución íntegra por CLI.

## Lo que sigue

`export_propios_v4` es ahora la fuente correcta y verificada de logs para
los 29 casos. `export_propios_v3` queda obsoleto (no se borra, por
instrucción expresa) y no debería usarse. Igual que con `v3`: la ausencia
de logs de `productcatalogservice` en 28/29 casos sigue siendo una
limitación real de la evidencia disponible, no un defecto de esta
recuperación.
