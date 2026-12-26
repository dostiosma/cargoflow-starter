# Automation - n8n

## Estado de la automatización (n8n)

- **Alcance del MVP.** WF1 (asignación automática) y WF2 (riesgo de retraso) son los únicos workflows incluidos en el MVP. WF3 (reporte diario) está expresamente fuera de su alcance y no forma parte de sus criterios de aceptación. El contrato de cada workflow está en la sección 9 de `CARGOFLOW_MASTER_SPEC.md`, que es la única fuente de verdad.
- **Datos que cada workflow toma de `GET /api/shipments`** (contrato del spec, sección 7, «`GET /api/shipments` — respuesta»; este README no declara que esa respuesta ya esté implementada): WF1 (Cron, `?status=pending`) usa solo `id`; WF2 (`?status=in_transit`) usa `id`, `assigned_at`, `estimated_delivery` y `priority`.
- **Datos válidos para WF2** (spec, sección 9, «Datos válidos para el cálculo de WF2»). Al comienzo de cada ejecución WF2 captura un único instante UTC y lo usa en todos los cálculos de esa pasada; no se aplica tolerancia de reloj en el MVP. WF2 solo calcula el riesgo de un Shipment si `assigned_at` y `estimated_delivery` tienen valor y pueden interpretarse como UTC, `estimated_delivery` es posterior a `assigned_at`, `assigned_at` no es posterior a ese instante y `priority` es `normal`, `high` o `critical`. Si no se cumple alguna condición, WF2 registra el Shipment y la condición, no envía su `PATCH` y continúa con los demás.
- **Errores de FastAPI en WF2** (spec, sección 9, «Errores de FastAPI en WF2»; contrato definido, no declarado como implementado). WF2 valida la lista completa antes del primer `PATCH`. Detiene la ejecución ante un error de consulta o una respuesta general inválida, un `id` ausente o inválido, una propiedad exigida ausente, un `PATCH` con 422, 401, 403 o 503, un timeout o error de comunicación. También detiene ante cualquier código no contemplado. Un `PATCH` con 5xx distinto de 503 se registra como resultado incierto y detiene la ejecución, sin reintento en esa pasada. Registra y continúa ante un `PATCH` con 400 (el Shipment ya no está en `in_transit`) o 404, y ante fechas o `priority` presentes pero nulas o inválidas.
- **Respuesta del `PATCH` de riesgo.** Un `PATCH` satisfactorio debe devolver el mismo `id` y un `delay_risk_score` no nulo que coincida con el enviado, con tolerancia absoluta de 1e-9. Una respuesta 200 que no lo cumple es un error de contrato y WF2 detiene la ejecución. Este README no declara que el backend ya lo cumpla ni que esté probado.
- **Alertas repetidas (comportamiento conocido del MVP).** Tras confirmar un `PATCH` con `delay_risk_score > 0.7`, FastAPI intenta publicar un evento `risk_alert`; la publicación es best-effort, de modo que ese intento puede no llegar a publicar el evento. Cuando la publicación tiene éxito, ejecuciones sucesivas pueden repetir el `risk_alert` de un mismo Shipment, porque WF2 envía un `PATCH` por cada Shipment válido en cada pasada. La deduplicación no forma parte del MVP y queda como mejora posterior; el spec no define ninguna.
- **Comprobación pendiente.** Auditar el consumidor React para verificar que los `risk_alert` repetidos no se conviertan en notificaciones acumulativas incorrectas. Este README no registra su resultado.
- **Fechas.** Se interpretan como UTC (spec, sección 6, «Convención temporal de las columnas `timestamp`»). React, Flutter y n8n deben interpretar expresamente como UTC los timestamps sin designador de zona (caso de compatibilidad con datos heredados o fuentes externas) y no deben depender de la interpretación local automática de su plataforma. Estado según la evidencia obtenida:
  - **Backend (FastAPI).** Serializa las fechas no nulas como instantes UTC con sufijo `Z` (spec, sección 6, «Serialización de las respuestas HTTP»; commit `98d790d`). Comprobación manual: el backend Docker se reconstruyó desde ese commit; la prueba aislada de `UtcTimestamp` dentro de Docker devolvió `2026-12-16T15:30:45.123456Z`; una consulta HTTP real devolvió `assigned_at` y `estimated_delivery` terminados en `Z` y `actual_delivery: null`. Es una comprobación puntual y no sustituye las pruebas de la sección 14.
  - **React.** Superó 440 pruebas distribuidas en las zonas de ejecución `UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo`, con el DOM idéntico en las cuatro.
  - **Flutter.** Sigue sin implementación Dart: su interpretación de fechas no está implementada ni comprobada.
  - **n8n.** WF2 completo no está implementado ni exportado, de modo que la interpretación UTC de su lógica no está comprobada. El prototipo parcial no calcula ni interpreta fechas.
- **Datos existentes.** La coherencia temporal de los datos ya almacenados no está verificada. El spec exige esa verificación antes de dar por implantada la convención UTC, separando recuentos informativos, inconsistencias reales y excepciones ya aceptadas, y sin corregir datos automáticamente. Este README no registra su resultado.
- **Estado de n8n.** La instancia de n8n comprobada es la versión 2.34.4. Una primera comprobación informó cero workflows procesados; ese resultado no permitía determinar cuántos workflows estaban configurados o activos. Una comprobación posterior encontró un prototipo parcial de WF2, auditado más abajo («Prototipo parcial de WF2»).
- **Implementación, configuración y pruebas.** Este README no declara que WF1 esté implementado, configurado ni probado: no hay evidencia registrada de ello. WF2 completo tampoco está implementado ni exportado: lo único que existe es el prototipo parcial de la sección siguiente, que no cumple el contrato del spec. Para WF2 siguen pendientes las pruebas de lógica aislada y de integración completa (spec, sección 14). Se registrará aquí cada workflow cuando exista una exportación versionada en `automation/` (sin credenciales), su configuración en la instancia y una prueba ejecutada con su resultado.

## Prototipo parcial de WF2

Auditoría del prototipo encontrado en la instancia de n8n contra los criterios del spec (sección 9, «Prototipo parcial de WF2»). **No es el WF2 de la sección 9**: no se declara, exporta ni versiona como WF2, no cuenta en la Definition of Done y no satisface el contrato completo.

**Composición.** Dos nodos: un Schedule Trigger (cada 15 minutos) y un HTTP Request (`PATCH`, autenticación Header Auth, cuerpo `delay_risk_score: 0.75`, dirigido a un Shipment concreto).

**Prueba manual real.**
1. La ejecución manual terminó correctamente.
2. FastAPI respondió con el Shipment actualizado.
3. Una consulta `GET` posterior devolvió `delay_risk_score: 0.75`: la persistencia queda confirmada a través de la API.

**Lo que esa prueba no observó.** Ninguna ejecución disparada por el Schedule Trigger; ningún evento `risk_alert` (el score 0.75 supera 0.7, así que FastAPI intentaría publicarlo tras el commit, pero ese intento no se ha observado y no se da por verificado); la validación de la respuesta del `PATCH`; la publicación o activación del workflow; el nombre de la cabecera de la credencial ni que ningún nodo o parámetro contenga su valor (no hay una exportación versionada del prototipo que revisar).

| Criterio (spec, sección 9) | Estado | Diferencias |
|---|---|---|
| Disparo con Cron cada 15 minutos | Cumple en parte | Configuración de 15 minutos observada; no se verificó la publicación ni la activación del workflow ni se observó ninguna ejecución programada. |
| `GET /api/shipments?status=in_transit` con `X-N8N-API-Key` | No cumple | No tiene ningún nodo de consulta: el `PATCH` apunta a un Shipment fijo. |
| Calcula `delay_risk_score` con la fórmula del MVP | No cumple | Envía la constante 0.75; no calcula nada. |
| `PATCH /api/shipments/{id}/risk` con un body válido | Cumple en parte | Un `PATCH` con body válido funcionó sobre un Shipment concreto y se confirmó la persistencia; no itera sobre la lista y no valida el `id` ni el score de la respuesta. |
| n8n no accede directamente a PostgreSQL ni publica eventos directamente | Cumple | Solo tiene los dos nodos descritos y llama a FastAPI. FastAPI persiste el `PATCH` y puede intentar publicar `risk_alert` tras el commit (el score 0.75 supera 0.7); ese evento no se observó. |
| Usa únicamente rutas autorizadas a la identidad de servicio | Cumple | La única llamada es `PATCH /api/shipments/{id}/risk`, una de las cuatro operaciones de la sección 10.2. |
| Credenciales en el sistema de credenciales de n8n | Cumple en parte | Usa una credencial de tipo Header Auth; sin exportación no se ha verificado que ningún nodo o parámetro contenga el valor. |

**Faltan para el contrato completo.** Consulta de la lista y validación completa antes del primer `PATCH`; cálculo con la fórmula; instante de referencia único por pasada; «Datos válidos para el cálculo de WF2»; política de «Errores de FastAPI en WF2»; validación de la respuesta del `PATCH` (mismo `id`, score igual al enviado con tolerancia de 1e-9). **Pendientes de ejecutar y registrar:** pruebas de lógica aislada y de integración completa de WF2 (spec, sección 14). La decisión de completar o reemplazar el prototipo está pendiente.

---

## F2b de WF2: lógica canónica aislada

**Estado.** La lógica de WF2 existe ahora como código versionado (`automation/wf2/wf2-logic.js`) y sus pruebas de lógica aislada se han ejecutado y su resultado real está registrado más abajo. Esta sección actualiza, solo para la lógica aislada, lo que dice «Implementación, configuración y pruebas» más arriba; no sustituye lo anterior. **No hay ninguna exportación de workflow ni ninguna verificación en n8n**, y WF2 sigue sin estar completo (ver «Qué sigue pendiente»).

**Archivos creados** (todos bajo `automation/wf2/`; este README es el único archivo existente que se modifica, y solo con esta sección):

| Archivo | Contenido |
|---|---|
| `wf2-logic.js` | Archivo canónico con cuatro fragmentos entre las marcas `// ==== FRAGMENTO <nombre> ====` y `// ==== FIN FRAGMENTO <nombre> ====`: `referencia`, `validacion`, `calculo` y `clasificacion`. No es un programa: cada fragmento es autocontenido y se evalúa por separado |
| `tests/harness.js` | Extrae cada fragmento del archivo canónico por sus marcas y lo evalúa con `node:vm` en un contexto aislado propio; `Date` está prohibido y vigilado en los fragmentos puros y es un espía de `Date.now` en `referencia`; comprobaciones de JSON puro e inmutabilidad de la entrada |
| `tests/oraculo.js` | Oráculo independiente: no importa ni ejecuta `wf2-logic.js`; fechas por lectura carácter a caracter y días sumando año por año; score por fracción exacta en `BigInt` y división larga (el redondeo half-up se decide con el dígito 16); clasificación por las tablas del spec |
| `tests/casos-fechas.js`, `tests/contratos.js`, `tests/pasada.js` | Datos de fechas con instantes calculados con Python `datetime`; comprobaciones de las estructuras del contrato; harness de pasada que emula el cableado secuencial (no es n8n) |
| `tests/*.test.js` | `estructura` (29 pruebas), `referencia` (7), `calculo` (31), `fechas` (447), `validacion-contrato` (117), `validacion-datos` (47), `clasificacion` (63), `pasada` (59), `oraculo` (8) y `zona` (3): 811 en total |
| `tests/huella.js`, `tests/matriz-zonas.js` | Huella SHA-256 de los resultados y ejecutor de la matriz de cuatro zonas |

**Funciones implementadas.** `referencia()` (la única que llama a `Date.now()`, una vez, como `BigInt(Date.now()) * 1000n`); `validar(entrada)` (comprobaciones de contrato en el orden del spec, gramática de fechas con aritmética entera y `BigInt`, condiciones de datos 1 a 4); `calcular(entrada)` (fórmula de la sección 6 en `BigInt`, redondeo half-up a 15 decimales, sin división de coma flotante); `clasificar(entrada)` (siete categorías; `configuracion_o_autorizacion` no se emite nunca) y `resumir(entrada)` (`recibidos`, `omitidos`, `patch_intentados` y `actualizados`).

**Comandos.** Desde la raíz del repositorio, con las herramientas integradas de Node.js (sin dependencias):

```
node --test automation/wf2/tests/*.test.js
TZ=America/Bogota node --test --test-reporter=tap automation/wf2/tests/*.test.js
node automation/wf2/tests/matriz-zonas.js
```

El último ejecuta la batería completa y de forma independiente con `TZ=UTC`, `TZ=America/Bogota`, `TZ=America/New_York` y `TZ=Asia/Tokyo`, y falla si hay pruebas fallidas, canceladas u omitidas, si el número de pruebas difiere entre zonas o si la huella de los resultados (`tests/huella.js`, SHA-256 de 3510 salidas) no es idéntica. Sin `TZ`, las 2 pruebas de `zona.test.js` que comprueban la zona pedida se omiten y se informan como omitidas.

**Ejecución registrada.** Fecha: 2026-12-20T21:40:07Z. Entorno: Linux x64, entorno de trabajo de Claude; **no** es la máquina local del autor del repositorio. Node.js v24.19.0 (la versión indicada para el entorno local) con `node automation/wf2/tests/matriz-zonas.js`:

| Zona | Pruebas ejecutadas | Superadas | Fallidas | Canceladas | Omitidas |
|---|---:|---:|---:|---:|---:|
| `UTC` | 811 | 811 | 0 | 0 | 0 |
| `America/Bogota` | 811 | 811 | 0 | 0 | 0 |
| `America/New_York` | 811 | 811 | 0 | 0 | 0 |
| `Asia/Tokyo` | 811 | 811 | 0 | 0 | 0 |

La huella de los resultados es idéntica en las cuatro zonas: `616e9e4807eb55857521ee2caac9935726fd6fae0d2ae697e718b60d9f3d83c2`. La misma matriz se ejecutó también con Node.js v22.24.0 en el mismo entorno, con el mismo resultado (811 pruebas superadas por zona, 0 fallidas y la misma huella). Esta ejecución no registra ninguna prueba en la máquina local: para registrarla, repetir `node automation/wf2/tests/matriz-zonas.js` allí y comparar la huella.

**Cobertura.** La batería cubre la sección 14 («Lógica aislada») salvo «Código real de los nodos», que necesita la exportación y queda fuera de F2b: la tabla de scores con tolerancia de 1e-9, el tiempo estimado derivado (2 y 8 horas), los microsegundos exactos, el caso frontera de 3.5 horas (`0.700000000000000`, no mayor que 0.7) y el redondeo half-up, la gramática de fechas completa con los límites 0001 y 9999 y el rango del instante UTC tras aplicar el offset, la lista y el UUID con duplicados sin distinguir mayúsculas, el orden de las comprobaciones de contrato, la primera condición incumplida, la prioridad exacta, todas las filas de las tablas de categorías y acciones del `GET` y del `PATCH`, las respuestas 200 inválidas, las estructuras exactas de `registro` y `resumen`, JSON puro, inmutabilidad de la entrada, lista vacía, todos omitidos, contadores e invariantes del resumen, reloj controlado y que `Date.now()` solo aparece en `referencia`, y que tras una acción de detención el harness de pasada no envía ningún `PATCH` más.

**Comportamientos que el contrato no define.** Las funciones de entrada no lanzan ante datos de FastAPI de cualquier forma. Para entradas fuera del contrato se eligió, sin cambiar el spec, la salida conservadora: una `llamada` con una forma que el contrato no define (código no entero, tipo de fallo desconocido, etc.) o una `referencia_us` que no es un instante válido se detienen como `resultado_inesperado`; `recibidos` conserva la longitud de la lista en los errores de contrato de las comprobaciones 4 a 6 (lectura literal de «lista JSON de objetos»); `resumir` lanza un error si recibe un resultado con acción distinta de `continuar`, para no presentar una pasada detenida como una pasada con resumen; y `-00:00` se acepta como offset porque la gramática del spec lo admite.

**Qué sigue pendiente.**
- Son pruebas de lógica aislada: **no se ejecutaron en n8n**, y los fragmentos no contienen adaptación a n8n.
- La versión de Node.js del entorno de pruebas **no se considera equivalente** a la de n8n.
- La integración con FastAPI y PostgreSQL sigue pendiente.
- La exportación JSON final de WF2 sigue pendiente, y con ella la prueba «Código real de los nodos» (que el texto de cada nodo coincida con su fragmento).
- La verificación de los nodos de n8n sigue pendiente.
- La exclusión entre ejecuciones concurrentes sigue pendiente.

**Criterio de cierre.** El spec da F2b por cerrada cuando existen los cuatro fragmentos, las pruebas de lógica aislada de la sección 14 (todas salvo «Código real de los nodos») se han ejecutado en las cuatro zonas y el resultado real está registrado en este README. La evidencia de esta sección corresponde a ese criterio; el cierre formal de F2b queda sujeto a la revisión de este bloque. Cerrar F2b no cumple por sí sola la Definition of Done de WF2.

### Reproducción local independiente

**Ejecución local del autor.** Fecha: 2026-12-21. Entorno: WSL Linux x64. Node.js v24.19.0. Rama de implementación: `feature/wf2-f2b-logic`, commit `1975e59`, posteriormente integrado en `main` mediante el PR #4.

Comando ejecutado desde la raíz del repositorio:

`node automation/wf2/tests/matriz-zonas.js`

| Zona | Pruebas ejecutadas | Superadas | Fallidas | Canceladas | Omitidas |
|---|---:|---:|---:|---:|---:|
| `UTC` | 811 | 811 | 0 | 0 | 0 |
| `America/Bogota` | 811 | 811 | 0 | 0 | 0 |
| `America/New_York` | 811 | 811 | 0 | 0 | 0 |
| `Asia/Tokyo` | 811 | 811 | 0 | 0 | 0 |

Huella SHA-256 de las 3510 salidas:

`616e9e4807eb55857521ee2caac9935726fd6fae0d2ae697e718b60d9f3d83c2`

La huella coincide con la ejecución comunicada por el entorno de Claude. Esta reproducción confirma el resultado en el entorno local del autor con Node.js v24.19.0. No demuestra compatibilidad con la versión de Node.js utilizada por n8n ni sustituye las pruebas de integración pendientes.

---

## F3a de WF2: contrato de integración con n8n

**Estado.** F3a es documental: define en `CARGOFLOW_MASTER_SPEC.md` el contrato de integración de los fragmentos canónicos de F2b con n8n («Fase F3a de WF2: contrato de integración con n8n», sección 9, y «Integración con n8n (fase F3b)», sección 14) y deja definida F3b, la fase posterior que implementa el workflow y lo valida en n8n. **No existe ningún workflow de WF2 ni exportación, no se creó ningún adaptador y no se ejecutó ninguna prueba de F3b.** Esta sección no sustituye lo anterior: la lógica canónica de F2b y su evidencia (sección «F2b de WF2: lógica canónica aislada») no cambian, y todo lo que se afirma aquí del comportamiento de n8n es evidencia informada o documentación consultada, no una verificación.

**Archivos del cambio de F3a.** Solo `CARGOFLOW_MASTER_SPEC.md` y este README. `automation/wf2/` (código y pruebas de F2b) permanece idéntico.

**Evidencia informada de la instancia aislada.** El autor informó las siguientes pruebas en una instancia aislada de n8n 2.34.4, con el nodo HTTP Request en su versión 4.5. No están versionadas en el repositorio: no hay exportaciones, datos de ejecución ni capturas, la fecha de cada prueba no está registrada y no se generaliza a otras versiones ni configuraciones.
1. `GET` real de FastAPI con `X-N8N-API-Key`.
2. Recepción de un Shipment real.
3. Validación con el fragmento canónico `validar()`.
4. Cálculo real con `calcular()`, con `BigInt`.
5. `PATCH` real, con la persistencia confirmada por un `GET` posterior.
6. Clasificación de respuestas reales 200, 400, 401, 403, 404 y 422.
7. Clasificación de respuestas 500 y 503 **simuladas** con servidores auxiliares: no las generó el `PATCH` real de FastAPI.
8. Captura de `ECONNREFUSED` con un servidor auxiliar.
9. Captura de `ECONNABORTED` con mensaje de timeout, por un timeout real de 1.000 ms con otro servidor auxiliar.
10. Una adaptación experimental de los errores de n8n a las entradas de `clasificar()`.

Con `On Error: Continue (using error output)`, los objetos de error pudieron consumirse conectando el Code a la salida principal (`Success`), mientras que la salida de error no entregó los datos esperados. Esa observación es de esa versión y esa configuración; F3a no la generaliza: el contrato exige conectar todas las salidas activas y reconocer los ítems por su estructura.

**Lo que esa evidencia no demuestra.** No cubre la captura del reloj con `Date.now()` en un nodo Code, Loop Over Items (salida `done`, cero ítems, correlación de ítems), Stop And Error, el resumen, la lista vacía ni todos los Shipments omitidos, el Schedule Trigger, la conservación de ejecuciones ni la concurrencia. Tampoco hay una prueba con un 503 real de FastAPI ni con 5xx reales.

**Documentación de n8n consultada.** Se consultó la documentación pública de n8n (docs.n8n.io) para fundamentar el diseño. Describe versiones actuales, no sustituye la verificación en la versión fijada y no se tomó como evidencia de la instancia:
- HTTP Request, historial de versiones: el nodo 4.5 está disponible desde n8n 2.33.0; con `On Error` en `Continue` o en `Continue (using error output)`, cada ítem de error trae `details` junto a `error` (mensaje, código HTTP y cuerpo); con `Response Format: Text` el cuerpo se mantiene como texto, y con JSON o Autodetect un cuerpo que es una lista JSON se divide en un ítem por elemento.
- Ajustes del nodo: `Always Output Data` devuelve un ítem vacío cuando el nodo no devuelve datos; `Execute Once` procesa solo el primer ítem.
- Loop Over Items: la documentación dice que la salida `done` combina todos los datos, sin precisar cuáles; por eso F3a no supone su contenido.
- Referencia a otros nodos: `first()`, `last()` y `all()` toman por defecto la primera ejecución del nodo; en un nodo Code, `itemMatching` recupera el ítem vinculado al de entrada; n8n vincula automáticamente los ítems cuando hay uno solo.

**Identidad del entorno (pendiente de captura).** El spec exige registrar aquí la identidad de la instancia antes de dar por válido un resultado de integración («Identidad del entorno de n8n»). Hoy no hay ningún dato capturado:

| Identidad | Valor registrado |
|---|---|
| Versión de n8n de la instancia aislada | Pendiente de captura (informada: 2.34.4) |
| Referencia de imagen declarada, con su digest si lo declara | Pendiente de captura |
| Digest de repositorio (`RepoDigests`) de la imagen en ejecución | Pendiente de captura |
| Identificador local (`Id`) de la imagen en ejecución | Pendiente de captura |
| `typeVersion` del nodo HTTP Request y de los demás nodos | Pendiente de captura (informado: 4.5 para HTTP Request) |
| Versión de Node.js de n8n | Pendiente de captura |

**Decisiones de F3a.** El detalle y el efecto de cada una están en «Estado de las decisiones de F3a» del spec. Cerradas en F3a, es decir, definidas como contrato y sin verificar todavía: el reconocimiento estructural de lo que entrega un nodo HTTP Request, el valor `no_reconocido` (compatible con F2b sin cambiar `wf2-logic.js`), `ECONNREFUSED` como `comunicacion`, `Response Format: Text` con respuesta completa, los nodos Code en el modo «una vez para todos los ítems», la correlación por vinculación de ítems, el nodo «resumen» con su rama sin bucle, la garantía mínima y R-END, la prueba de un 503 real, la identidad del entorno y los tres criterios de cierre. Pendientes y sin resolver por suposición: la ubicación del código de adaptación (A o B), `On Error: Continue` con una única salida, `Always Output Data`, el fallo `no_reconocido` del `PATCH` como incierto (exigiría cambiar F2b), la ubicación de las pruebas nuevas de `no_reconocido`, las propiedades de la exportación que se verifican, la vigilancia de R-END, la exclusión entre ejecuciones y el límite de espera de bloqueo del `PATCH` de riesgo.

**Qué sigue pendiente.**
- F3b: el workflow, su exportación, los adaptadores, su composición con los fragmentos y las pruebas `M-01` a `M-24`.
- Las pruebas previas a la producción `P-01` a `P-04`.
- La captura de la identidad del entorno y de las estructuras que entrega n8n 2.34.4.
- La integración con FastAPI y PostgreSQL, y la verificación de los nodos de n8n, siguen pendientes.
- La exclusión entre ejecuciones sigue pendiente y es bloqueante para producción.
- La versión de Node.js del entorno de las pruebas de F2b no se considera equivalente a la de n8n.
