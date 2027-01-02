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
  - **n8n.** WF2 completo no está implementado ni exportado. La interpretación UTC de su lógica se probó de forma aislada en F2b, en cuatro zonas; dentro de n8n no está comprobada. El prototipo parcial no calcula ni interpreta fechas.
- **Datos existentes.** La coherencia temporal de los datos ya almacenados no está verificada. El spec exige esa verificación antes de dar por implantada la convención UTC, separando recuentos informativos, inconsistencias reales y excepciones ya aceptadas, y sin corregir datos automáticamente. Este README no registra su resultado.
- **Estado de la instancia existente de n8n.** La versión 2.34.4 fue informada en una comprobación anterior; no hay evidencia capturada que permita verificar la versión que ejecuta actualmente esa instancia. La captura CLI registrada en la sección F3a (`M-01`, parcial) corresponde a la instancia aislada de integración, no a la instancia existente. Una primera comprobación de la instancia existente informó cero workflows procesados; ese resultado no permitía determinar cuántos workflows estaban configurados o activos. Una comprobación posterior encontró un prototipo parcial de WF2, auditado más abajo («Prototipo parcial de WF2»).
- **Implementación, configuración y pruebas.** Este README no declara que WF1 esté implementado, configurado ni probado: no hay evidencia registrada de ello. No hay evidencia de que exista el workflow completo de WF2 ni hay exportación: lo documentado en la instancia existente es el prototipo parcial de la sección siguiente, a partir de una comprobación anterior (su existencia actual no se ha verificado), y no cumple el contrato del spec. Las pruebas informadas en una instancia aislada (sección F3a) son experimentos no versionados. La matriz de pruebas aisladas de F2b ya se ejecutó y su resultado está registrado en «F2b de WF2: lógica canónica aislada»; siguen pendientes la integración real con n8n y las verificaciones del workflow exportado (spec, sección 14). Se registrará aquí cada workflow cuando exista una exportación versionada en `automation/` (sin credenciales), su configuración en la instancia y una prueba ejecutada con su resultado.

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

**Faltan para el contrato completo.** Consulta de la lista y validación completa antes del primer `PATCH`; cálculo con la fórmula; instante de referencia único por pasada; «Datos válidos para el cálculo de WF2»; política de «Errores de FastAPI en WF2»; validación de la respuesta del `PATCH` (mismo `id`, score igual al enviado con tolerancia de 1e-9). **Pendiente de ejecutar y registrar:** las pruebas de integración completa de WF2 (spec, sección 14); la lógica aislada se probó después, en F2b. La decisión de completar o reemplazar el prototipo está pendiente.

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

**Criterio de cierre.** El spec da F2b por cerrada cuando existen los cuatro fragmentos, las pruebas de lógica aislada de la sección 14 (todas salvo «Código real de los nodos») se han ejecutado en las cuatro zonas y el resultado real está registrado en este README. La evidencia de esta sección corresponde a ese criterio. F2b está cerrada formalmente por el autor el 28 de diciembre de 2026, con base en ese criterio de cierre del spec y en la evidencia registrada: 811 pruebas superadas en cada una de las cuatro zonas horarias (`UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo`) y la huella SHA-256 `616e9e4807eb55857521ee2caac9935726fd6fae0d2ae697e718b60d9f3d83c2`. Cerrar F2b no significa que WF2 esté completo ni que la integración real con n8n esté validada, y no cumple por sí sola la Definition of Done de WF2.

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

**Estado.** F3a es documental: define en `CARGOFLOW_MASTER_SPEC.md` el contrato de integración de los fragmentos canónicos de F2b con n8n («Fase F3a de WF2: contrato de integración con n8n», sección 9, y «Integración con n8n (fase F3b)», sección 14). F3a fue aprobada y cerrada documentalmente por el autor el 28 de diciembre de 2026. F3b está en curso: existe un borrador de `WF2-CargoFlow-F3b` en n8n Self Hosted 2.34.4, inactivo y ejecutado manualmente; los adaptadores y su composición están implementados en el worktree; la batería local tiene 78 pruebas aprobadas. En integración, `M-01`, `M-11` y `M-12` están superadas; `M-02` conserva un registro incompleto. `M-03` a `M-10` y `M-13` a `M-24` siguen pendientes. La exportación final versionada y su auditoría mediante `M-23` siguen pendientes. Este README registra evidencia y estado sin sustituir la fuente normativa ni ampliar el contrato del spec.

| Elemento | Estado |
|---|---|
| Prototipo parcial de dos nodos (sección «Prototipo parcial de WF2») | Documentado a partir de una comprobación anterior de la instancia; su existencia actual no se ha verificado. No es WF2 |
| Experimentos en la instancia aislada, incluida una adaptación experimental de errores | Informados por el autor y no versionados. No son el workflow completo ni los adaptadores del contrato |
| Workflow de F3b en n8n | Borrador de `WF2-CargoFlow-F3b` en n8n 2.34.4, inactivo; la exportación final no está versionada ni auditada, y la validación completa sigue pendiente |
| Adaptadores del contrato | Implementados en `automation/wf2/wf2-n8n-adapters.js` en el worktree F3b; su composición tiene pruebas locales |
| Exportación final versionada | No existe |
| Pruebas `M-01` a `M-24` de F3b y `P-01` a `P-04` | `M-01`, `M-11` y `M-12` superadas; `M-02` ejecutada con registro incompleto; `M-03` a `M-10` y `M-13` a `M-24` pendientes; `P-01` a `P-04` pendientes |

**Archivos de esta entrega F3a.**

La fuente normativa y única fuente de verdad del contrato es `CARGOFLOW_MASTER_SPEC.md`. Este README registra evidencia, estado y resultados de validación; no sustituye ni amplía el contrato definido en la especificación.

La entrega incluye además seis artefactos auxiliares de la investigación sintética de `runIndex`, ubicados en `automation/investigacion-runindex/`:

- `SHA256SUMS`
- `harness.js`
- `package.json`
- `package-lock.json`
- `reproducir.sh`
- `salida.txt`

Estos artefactos documentan y permiten reproducir la investigación; no son el workflow WF2, no implementan sus adaptadores ni forman parte de su runtime. Las dependencias de `package.json` y `package-lock.json` pertenecen exclusivamente al arnés de investigación y se instalan en una carpeta temporal. No añaden dependencias de ejecución a CargoFlow.

`automation/wf2/` (código y pruebas históricas de F2b) permanece idéntico.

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

Con `On Error: Continue (using error output)`, los objetos de error pudieron consumirse conectando el Code a la salida principal (`Success`), mientras que la salida de error no entregó los datos esperados. Esa observación es de esa versión y esa configuración; el contrato anterior a F3a-P2 exigía conectar todas las salidas activas y reconocer los ítems por su estructura. F3a-P2 sustituyó la exigencia de conectar todas las salidas por una única salida principal; el reconocimiento por estructura se mantiene. La lectura del código de 2.34.4 (más abajo) ofrece una explicación posible, no confirmada en la instancia: el motor no reconoce como error el ítem `{ error, details }`.

**Lo que esa evidencia no demuestra.** No cubre la captura del reloj con `Date.now()` en un nodo Code, Loop Over Items (salida `done`, cero ítems, correlación de ítems), Stop And Error, el resumen, la lista vacía ni todos los Shipments omitidos, el Schedule Trigger, la conservación de ejecuciones ni la concurrencia. Tampoco hay una prueba con un 503 real de FastAPI ni con 5xx reales.

**Documentación de n8n consultada.** Se consultó la documentación pública de n8n (docs.n8n.io) para fundamentar el diseño. Describe versiones actuales, no sustituye la verificación en la versión fijada y no se tomó como evidencia de la instancia:
- HTTP Request, historial de versiones: el nodo 4.5 está disponible desde n8n 2.33.0 y añade `details` a ítems de error cuando `On Error` continúa. La documentación lo describe para cada ítem de error, con mensaje, código HTTP y cuerpo. En el código de 2.34.4 solo lo llevan los errores de una petición ya creada, y sin respuesta HTTP esos dos campos no contienen un código HTTP ni un cuerpo. El contrato sigue al código («Lectura estática», más abajo).
- HTTP Request, formato de respuesta: la documentación dice que con `Response Format: Text` el cuerpo se mantiene como texto y que con JSON o Autodetect una lista se divide en un ítem por elemento. Para la configuración de WF2, el código de 2.34.4 muestra otra cosa: solo los objetos y arrays se convierten en texto, y con respuesta completa las listas no se dividen.
- Ajustes del nodo: la documentación dice que `Always Output Data` devuelve un ítem vacío cuando el nodo no devuelve datos; en el código lo decisivo es que la salida principal quede vacía, aunque haya datos en la de error. `Execute Once` procesa solo el primer ítem.
- Loop Over Items: la documentación dice que la salida `done` combina todos los datos, sin precisar cuáles; por eso F3a no supone su contenido.
- Referencia a otros nodos: la referencia de expresiones dice que `first()`, `last()` y `all()` sin `runIndex` toman la primera ejecución del nodo; otras páginas de la documentación hablan de la ejecución actual o de la más reciente, y el código de 2.34.4 selecciona la ejecución más reciente. El contrato no depende de ello. En un nodo Code, `itemMatching` recupera el ítem vinculado al de entrada; n8n vincula automáticamente los ítems cuando hay uno solo.

**Lectura estática del código de n8n (2026-12-26 y 2026-12-27).** Se leyó el código público de `n8n-io/n8n`, etiqueta `n8n@2.34.4` (commit `a2526d8e9e0c6c081f48f092152db3e5c938fe06`). No es una ejecución ni demuestra que la imagen en uso contenga ese código. El detalle (`L-1` a `L-12`) está en el spec, «Fase F3a de WF2». Lo principal, que F3b debe confirmar:
- Con respuesta completa y `Response Format: Text`, el HTTP Request 4.5 emite un ítem por cada ítem de entrada o falla. Con esa respuesta, una lista JSON no se divide.
- Con `Continue (using error output)`, un error de una petición ya creada (`{ error, details }`) sale por la salida principal, y lo que el nodo lanza antes de crearla (`{ error }`), por la de error. Sin respuesta HTTP, `details.httpCode` puede ser el código del error y `details.body` es `null`.
- Con `Always Output Data` activado, n8n puede añadir un ítem vacío a la salida principal cuando esta queda vacía, aunque haya un ítem por la salida de error. Si ambas salidas están conectadas al mismo nodo Code, este puede ejecutarse por ambas rutas, como ocurrió en B.
- El modo `Text` no garantiza que el cuerpo llegue como texto ni que sea el original: solo vuelve a serializar objetos y arrays; un número, un booleano o `null` llegan como primitivos, y un cuerpo vacío queda sin valor.
- Si no se desactiva expresamente, el nodo sigue las redirecciones.
- Si una iteración no devuelve ningún ítem a Loop Over Items, no hay `done`.
- `all()` usa la salida `0` cuando no encuentra conexión entre el nodo que evalúa y el nodo leído (`sourceIndex ?? 0`): leer «resumen» desde otra rama no provoca por sí solo un error de conexión. Falta comprobarlo con el workflow exportado (M-10); no convierte la guardia en una garantía.
- La sintaxis anterior `$node["nombre"].runIndex` devuelve el índice de la última ejecución registrada de un nodo, o `-1` sin datos; `$('nombre')` no la tiene. La documentación oficial de la fecha de la etiqueta no menciona `$node` (`n8n-docs`, commit `1074136`), así que no es un contrato estable.
- `isExecuted` solo indica que un nodo tiene datos de ejecución. En 2.34.4, sin `runIndex`, `first()`, `last()` y `all()` seleccionan la ejecución más reciente del nodo, en expresiones y en nodos Code; dentro de esa ejecución devuelven, respectivamente, el primer ítem, el último y todos.

**Comprobaciones en el entorno de trabajo de Claude (2026-12-26 y 2026-12-27), no en n8n ni en la máquina del autor.** Node.js v22.24.0.
- Se cargaron los fragmentos con `tests/harness.js` y el oráculo de `tests/oraculo.js`, sin modificarlos: con `{ "tipo": "fallo", "fallo": "no_reconocido" }`, `validar` y `clasificar` dan `resultado_inesperado` y `detener`; el oráculo da `resultado_incierto` y `detener`.
- Con `axios` 1.18.0 aislado (la versión que declara ese código; no es el nodo de n8n), un cuerpo JSON interpretado y vuelto a serializar cambia `0.700000000000000` por `0.7`.
- `createErrorDetails`, copiado del código de 2.34.4 (solo se cambió la forma de importar), con `n8n-workflow` 2.34.2 (la versión que declara esa etiqueta) y `axios` 1.18.0 aislados: `ECONNREFUSED`, un timeout y una URL mal formada dan `{ error, details }`, con `httpCode` igual al código del error y `body` en `null`. No es el nodo ni n8n en ejecución.
- `validar` y `clasificar`, sin modificar, con `cuerpo` `null`, números, booleanos, `""` y texto: en un 200 dan `error_de_contrato` y en un 500 del `PATCH`, `resultado_incierto`.
- La condición de la guardia candidata, `$('resumen').isExecuted && $('resumen').all().length === 1`, evaluada con el motor de expresiones de `n8n-workflow` 2.34.2 y datos de ejecución sintéticos: es falsa si «resumen» no se ejecutó, no entregó ítems o entregó dos en una ejecución; es **verdadera** con un ítem inválido, con dos ejecuciones de un ítem y con una primera ejecución sin ítems seguida de otra con uno. En otra evaluación de la misma versión, con dos ejecuciones de varios ítems cada una, las tres lecturas sin `runIndex` seleccionaron la ejecución más reciente y, dentro de ella, `first()` devolvió el primer ítem, `last()` el último y `all()` todos. Con «resumen» en una rama y el nodo evaluador en otra, sin conexión descubrible, la condición fue verdadera con un único ítem y no hubo error de conexión. Nada de esto es n8n ejecutando un workflow, y no se generaliza a otras versiones.
- `$node["resumen"].runIndex === 0` añadida a la condición candidata (2026-12-27), con el motor de ejecución `n8n-core` 2.34.2, el nodo IF 2.3 compilado de la etiqueta, `n8n-workflow` 2.34.2, `@n8n/expression-runtime` 0.25.0 e `isolated-vm` 6.2.0; los nodos que producen las ejecuciones de «resumen» eran sustitutos. Los motores `legacy` y `vm` dieron lo mismo. El arnés, sus dependencias fijadas y su salida están en `automation/investigacion-runindex/`; `bash automation/investigacion-runindex/reproducir.sh` repite la matriz y falla si difiere de `salida.txt`. Se reprodujo desde cero el 2026-12-27 con Node.js 22.24.0 (npm 10.9.9) y 24.19.0 (npm 11.21.3), en Linux x64. En su salida, `reg n / m` son `n` entradas de «resumen» en `runData` frente a `m` llamadas a `execute()` del nodo sustituto; no son `m` ejecuciones equivalentes del nodo: en K la segunda llamada devuelve `null` y no deja entrada, y en L las dos llamadas son dos intentos de una misma ejecución. En la tabla, «ejecución» significa una entrada en `runData`. Resultado de cada condición:

| Datos de «resumen» | `runIndex` | Candidata | Con `runIndex === 0` |
|---|---|---|---|
| Sin datos | -1 | Falsa | Falsa |
| Una ejecución sin ítems o con dos | 0 | Falsa | Falsa |
| Una ejecución con un ítem, válido o inválido | 0 | Verdadera | Verdadera |
| Dos o tres ejecuciones de un ítem | 1 o 2 | Verdadera | Falsa |
| Dos ejecuciones: la primera sin ítems y la última con uno | 1 | Verdadera | Falsa |
| Dos ejecuciones: la última sin ítems o con dos | 1 | Falsa | Falsa |
| Dos llamadas al nodo sustituto, la segunda devuelve `null` y no deja entrada en `runData` | 0 | Verdadera | Verdadera |
| Una ejecución con un reintento tras fallar: dos llamadas y una entrada en `runData` | 0 | Verdadera | Verdadera |

**Interpretación de `estado` en la salida A-L.** El campo procede de `run.status`, es decir, del estado final de la ejecución sintética administrada por `WorkflowExecute`. Los nodos `test.pass` utilizados como inicio y como destinos de las salidas del IF devuelven los ítems que reciben sin validar la condición. Por eso `estado success` puede aparecer tanto cuando la condición es verdadera como cuando es falsa: significa que la ejecución sintética terminó sin una excepción que la hiciera fallar. El resultado de cada condición está en las columnas `actual` y `alt`. `estado success` no demuestra que la guardia haya aceptado el caso, que R-END esté garantizado ni que un workflow real de n8n haya terminado correctamente.

**Reproducción independiente en el entorno local del autor (2026-12-27).** Se ejecutó `./automation/investigacion-runindex/reproducir.sh` desde la raíz del Worktree en Linux x86_64, con Node.js v24.19.0 y npm 11.17.0. El script verificó las huellas de los artefactos, obtuvo la etiqueta y el commit fijados de n8n, instaló las dependencias con `npm ci`, reconstruyó `isolated-vm`, compiló el nodo IF y comprobó su huella. Los motores `legacy` y `vm` produjeron la misma matriz A-L y la comparación con `salida.txt` terminó con `OK: la matriz coincide con salida.txt`. Esta reproducción verifica el arnés sintético en ese entorno local; no equivale a ejecutar un workflow en una instancia real de n8n ni sustituye las pruebas de F3b.

**Identidad del entorno (capturas parciales: 2026-12-28 y 2026-12-29).** La captura de la instancia aislada se realizó con Docker en ejecución. La identidad de imagen, versión y runtime quedó registrada. El inventario temporal de nodos se capturó el 2026-12-29 y permitió completar M-01. Los typeVersion y propiedades de la exportación definitiva de WF2 se verificarán mediante M-23.

| Identidad | Valor registrado |
|---|---|
| Versión de n8n de la instancia aislada | `2.34.4` (capturada mediante CLI dentro del contenedor) |
| Referencia de imagen declarada | `n8nio/n8n:2.34.4@sha256:f69bad7a699300702af665b9f13fc67455b93c9fb9174bca6c37f3d4a47b8583` |
| Digest de repositorio (`RepoDigests`) de la imagen en ejecución | `n8nio/n8n@sha256:f69bad7a699300702af665b9f13fc67455b93c9fb9174bca6c37f3d4a47b8583` |
| Identificador local (`Id`) de la imagen en ejecución | `sha256:f69bad7a699300702af665b9f13fc67455b93c9fb9174bca6c37f3d4a47b8583` |
| Versión de Node.js de n8n | `v24.18.0` |
| Zona horaria del proceso | `TZ=America/New_York`; `GENERIC_TIMEZONE=America/New_York` |
| Motor backend (`N8N_EXPRESSION_ENGINE`) | Variable no definida. Para n8n 2.34.4, el valor predeterminado documentado del motor backend es `legacy` (no se fijó mediante variable de entorno). Fuente: https://github.com/n8n-io/n8n-docs/blob/main/docs/deploy/host-n8n/configure-n8n/expression-engines.md. |
| `typeVersion` de los nodos | Inventario temporal capturado el 2026-12-29: Schedule Trigger 1.3; Code (5) 2; HTTP Request (2) 4.5; Loop Over Items (`splitInBatches`) 3; Stop And Error 1; Switch 3.4; IF 2.3; Split Out 1. La exportación final de WF2 deberá verificarse nuevamente mediante M-23. |
| Propiedades de la exportación | Capturadas en el JSON del inventario temporal; las propiedades de la exportación final de WF2 siguen pendientes. |

El contenedor declara una referencia fijada por digest y su `RepoDigests` coincide con ese digest. El identificador local se registra por separado, aunque su valor hexadecimal coincida.

**Inventario temporal de nodos (2026-12-29; no es WF2).** Se exportó el borrador `M-01-inventario-nodos-wf2`, con 13 nodos, `active: false` y cero conexiones efectivas. La exportación contiene las propiedades de primer nivel `name`, `nodes`, `pinData`, `connections`, `active`, `settings`, `versionId`, `meta`, `nodeGroups`, `id` y `tags`. En `settings` aparecen `executionOrder`, `binaryMode` y `availableInMCP`, con valores `v1`, `separate` y `false`, respectivamente. `meta` contiene `instanceId`. Los objetos de nodo tienen las propiedades `id`, `name`, `parameters`, `position`, `type` y `typeVersion`. No aparece la propiedad `credentials` en ninguno. Las propiedades de `parameters` observadas por tipo son: Code (`jsCode`), HTTP Request (`options`), Loop Over Items (`options`), Stop And Error (ninguna), Switch (`options`, `rules`), IF (`conditions`, `options`), Split Out (`options`) y Schedule Trigger (`rule`). Los Code conservan el código de ejemplo predeterminado de n8n. Este inventario solo captura tipos, versiones y estructura; no es una implementación de WF2 ni su exportación final. Los datos definitivos deberán contrastarse nuevamente con la exportación de WF2 mediante M-23.

La captura del inventario temporal completó M-01: quedaron registrados los typeVersion de los nodos inventariados y las propiedades de esa exportación. La exportación final de WF2 se verificará mediante M-23. Esta captura no valida por sí sola la integración funcional de WF2 con n8n.

**Sonda `M-02` del HTTP Request (evidencia ampliada con Code conectado; registro todavía incompleto).**

Se ejecutó la matriz de cuatro configuraciones en el workflow desechable `M-02-sonda-http-request`, en la instancia aislada de n8n 2.34.4, con HTTP Request `typeVersion` 4.5 (identidad capturada mediante M-01). La sonda tenía un Manual Trigger, un HTTP Request y un nodo Code conectado a sus salidas. El Code se configuró en modo `Run Once for All Items` y ejecutó `return $input.all();`, por lo que actuó como sonda de paso: permitió observar los ítems que recibía y comprobar que los devolvía sin transformarlos. En A y B se conectaron las dos salidas del HTTP Request (`Success` y `Error`) al mismo Code; en C y D se conectó su única salida principal. Para cada escenario se ejecutó individualmente `Execute step` en el HTTP Request y después en el Code, cambiando la URL según el caso. No se ejecutó el workflow completo desde el Manual Trigger.

Configuración común: método GET; credencial Header Auth desechable seleccionada (`M02descartable-05`); `Never Error` activado; `Response Format: Text`; `Include Response Headers and Status` activado; redirecciones y reintentos desactivados; timeout de 1.000 ms. Estos parámetros se mantuvieron al comparar A-D. Solo variaron `On Error` y `Always Output Data`, según la matriz.

La matriz prevista contiene 17 escenarios por configuración: 68 combinaciones. Se ejecutaron 16 escenarios en cada configuración y quedó bloqueado uno (credencial ausente): **64 ejecuciones del HTTP Request y 4 escenarios bloqueados**. El Code registró 16 invocaciones en A, 17 en B, 16 en C y 16 en D: **65 invocaciones y 65 ítems de salida**. La diferencia se debe exclusivamente a B-17, en el que las dos salidas del HTTP Request produjeron dos ejecuciones independientes del Code, cada una con un ítem. C-01 tuvo un intento inicial que devolvió un error de URL; se repitió y la ejecución incluida en la matriz obtuvo HTTP 200. El intento inicial no forma parte de las 64 ejecuciones contabilizadas.

| Configuración | `On Error` | `Always Output Data` | Escenarios HTTP ejecutados | Invocaciones de Code | Bloqueados |
|---|---|---:|---:|---:|---:|
| A | `Continue (using error output)` | Desactivado | 16 | 16 | 1 |
| B | `Continue (using error output)` | Activado | 16 | 17 | 1 |
| C (adoptada) | `Continue` | Desactivado | 16 | 16 | 1 |
| D | `Continue` | Activado | 16 | 16 | 1 |
| **Total** | | | **64** | **65** | **4** |

**Transmisión al nodo Code.**

En los escenarios ejecutables, el Code recibió los ítems producidos por las salidas conectadas y devolvió el mismo contenido mediante `return $input.all()`. Se comprobó así la transmisión HTTP Request → Code y el número de invocaciones. Esto no valida los adaptadores de WF2: el Code de la sonda no transforma ni clasifica los ítems.

La excepción de cardinalidad fue B-17 (URL sin esquema). El HTTP Request produjo un ítem vacío `{}` por `Success` y un ítem con el error textual por `Error`. El Code mostró `Run 1 of 2` con `{}` y `Run 2 of 2` con el error; fueron dos ejecuciones independientes de un ítem cada una, no un único lote de dos ítems.

**Resultados observados y estructuras saneadas.**

Las respuestas HTTP observadas tienen las propiedades de primer nivel `headers`, `statusCode` y `statusMessage`, y `body` cuando existe. `headers` es un objeto. El tipo y la presencia de `body` varían:

| Escenario | Resultado observado |
|---|---|
| 200, lista | `body` es texto JSON: `[{"probe":"list"}]` |
| 200, lista vacía | `body` es el texto `[]` |
| 200, objeto | `body` es texto JSON: `{"probe":true}` |
| 200, número | `body` es el número `42` |
| 200, booleano | `body` es el booleano `true` |
| 200, `null` | `body` existe y su valor es `null` |
| 200, cadena JSON | `body` es la cadena `texto-json` |
| 200, texto plano | `body` es la cadena `texto plano de prueba`; `content-type` es `text/plain; charset=utf-8` |
| 200, cuerpo vacío | No existe la propiedad `body`; se conservan cabeceras y estado |
| 400 | `body` es `Error 400 simulado`; estado 400 `Bad Request` |
| 302 | `body` es `Redireccion simulada`; estado 302 `Found`; cabecera `location: /200-list`. No se siguió la redirección |
| 503 | `body` es `Servicio no disponible simulado`; estado 503 `Service Unavailable`. Lo generó el servidor auxiliar del puerto 8081, no FastAPI |
| Conexión rechazada | `error` es un objeto con `message`, `name`, `stack` y `code`; `code` es `ECONNREFUSED`. `details` es un objeto con `message`, `httpCode`, `body` y `context`; `httpCode` es `ECONNREFUSED`, `body` es `null` y `context.itemIndex` es `0` |
| Timeout | `error` es un objeto con `message`, `name`, `stack` y `code`; `code` es `ECONNABORTED`. `details` contiene `message`, `httpCode`, `body` y `context`; `httpCode` es `ECONNABORTED`, `body` es `null` y `context.itemIndex` es `0` |
| URL con esquema mal formada (`http://[::1`) | `error` es un objeto con `code: ERR_INVALID_URL` e `input: http://[::1`. `details` contiene `message`, `httpCode`, `body` y `context`; `httpCode` es `ERR_INVALID_URL` y `body` es `null` |
| Credencial ausente | **Bloqueado:** n8n no permitió ejecutar el nodo sin seleccionar una credencial. No se obtuvo una respuesta ni se capturó la forma de un error producido por esa condición |
| URL sin esquema | `error` es una cadena que indica que la URL debe comenzar por `http` o `https`; no se observó `details` |

Los elementos de respuesta HTTP y los errores de petición que sí se ejecutaron produjeron un ítem por salida observada, salvo el caso B-17 descrito a continuación. Los errores sin respuesta HTTP no deben interpretarse como códigos HTTP: `details.httpCode` conserva el código interno del error de red o de URL.

**Rutas observadas por configuración.**

- **A:** las respuestas HTTP, incluidos 400, 302 y 503, llegaron por `Success`. También llegaron por `Success` los objetos de error de `ECONNREFUSED`, timeout y URL con esquema mal formada. La URL sin esquema llegó por `Error`. El Code se ejecutó una vez por cada escenario ejecutable y recibió un ítem.
- **B:** las respuestas HTTP y los objetos de error de `ECONNREFUSED`, timeout y URL con esquema mal formada llegaron por `Success`. La URL sin esquema (B-17) produjo un ítem vacío `{}` por `Success` y el error textual por `Error`; el Code se ejecutó dos veces, `Run 1 of 2` con `{}` y `Run 2 of 2` con el error, un ítem en cada ejecución. Los otros 15 escenarios ejecutables produjeron una invocación del Code cada uno.
- **C:** los 16 escenarios ejecutables produjeron un ítem por la única salida principal, incluidos los errores de conexión, timeout, URL mal formada y URL sin esquema. El Code se ejecutó una vez por escenario.
- **D:** los 16 escenarios ejecutables produjeron un ítem por la única salida principal, incluidos los errores de conexión, timeout, URL mal formada y URL sin esquema. El Code se ejecutó una vez por escenario. Aunque `Always Output Data` estaba activado, no se observó un ítem vacío adicional: el error de la URL sin esquema ya ocupaba la salida principal.

En A y B, `Never Error` mantuvo las respuestas HTTP no 2xx por `Success`. Los errores de una petición ya creada también se observaron por `Success`; el error textual previo al envío de la URL sin esquema salió por `Error`.

La credencial ausente quedó bloqueada en A, B, C y D; no debe contarse como un error observado ni como un escenario superado. Los ensayos ejecutables utilizaron la credencial seleccionada.

El 503 lo generó el servidor auxiliar del puerto 8081, no FastAPI. El puerto 8082 se utilizó para provocar `ECONNREFUSED` y el puerto 8083 para el timeout. El fixture principal del puerto 8080 generó los demás casos HTTP. Las cabeceras `Date` corresponden al momento de cada ejecución y pueden variar entre escenarios; no forman parte del contrato de los cuerpos ni de la clasificación.

**Limitaciones que mantienen M-02 incompleta.**

- El caso de credencial ausente quedó bloqueado en A, B, C y D: n8n no permitió ejecutar el nodo sin una credencial seleccionada. No se modificó ni eliminó la credencial para forzar el escenario. Por tanto, la forma y la ruta de ese error siguen sin verificarse.
- No se registró sistemáticamente el estado final de n8n para cada escenario; se conservaron las observaciones de los nodos HTTP Request y Code, no un registro formal de estado por ejecución.
- Los resultados saneados y los conteos están documentados en este README y en la evidencia de la sesión, pero no se versionaron los datos de ejecución individuales de la sonda.
- La exportación JSON de `M-02-sonda-http-request` correspondiente a D se conserva en `automation/wf2/test-support/exports/M-02-sonda-http-request-D.json`. Su SHA-256 es `9e1b5769767a492bb80b5c5e7f177636dc13276af5132409a640034f60ad1aac`. La auditoría confirma los tres nodos, la conexión de la salida principal al Code, los parámetros de D y que el workflow estaba inactivo. El archivo no acredita las configuraciones A, B y C ni sustituye los datos de ejecución.
- El Code de la sonda solo devuelve los ítems sin transformarlos. La matriz verifica la transmisión y las invocaciones, no la implementación ni el resultado de los adaptadores de WF2.
- La sonda no demuestra R-END ni el comportamiento del workflow completo de WF2.

Por tanto, M-02 **no se declara superada**. La matriz ya verifica las salidas del HTTP Request y su transmisión al Code conectado: 64 escenarios HTTP ejecutados, 65 invocaciones del Code y 4 escenarios bloqueados. Siguen pendientes el caso de credencial ausente, el registro sistemático del estado final por escenario y la conservación versionada de los datos de ejecución saneados. La matriz tampoco sustituye las pruebas de los adaptadores ni demuestra R-END o el comportamiento del workflow completo de WF2.


**Integración M-11 en n8n y FastAPI (2027-01-01, America/Bogota; registros del proxy en UTC 2027-01-02).**

**Entorno y datos.** Workflow `WF2-CargoFlow-F3b` en n8n Self Hosted 2.34.4, mantenido inactivo y ejecutado manualmente. FastAPI y PostgreSQL en el proyecto Docker desechable `cargoflow-wf2-integration`, base `cargoflow_wf2`. Se prepararon seis Shipments `in_transit`, con prioridades normal, retardos distintos (5, 15, 30, 45, 60 y 90 minutos al sembrar los datos) y tiempos estimados distintos (120, 150, 180, 210, 240 y 270 minutos). Los UUID fueron únicos. El GET real devolvió exactamente los seis identificadores y el orden contractual: casos 01, 06, 05, 04, 03 y 02.

**Ejecución positiva: seis respuestas 200 reales.** Se ejecutó el workflow completo contra FastAPI real. El resumen fue `recibidos: 6`, `omitidos: 0`, `patch_intentados: 6`, `actualizados: 6`. Los seis resultados de `clasificación` fueron `riesgo_actualizado`, con el ID correspondiente y código 200. El adaptador/clasificador validó el ID y la coincidencia del score devuelto con el enviado dentro de la tolerancia contractual de `1e-9`. Una nueva consulta GET a FastAPI confirmó la persistencia de los seis scores, con diferencia `0.0` frente a los ecos PATCH:

| Caso | Score persistido |
|---|---:|
| M11-Caso-01 | 0.057191574111111 |
| M11-Caso-06 | 0.277270329234568 |
| M11-Caso-05 | 0.211929120388889 |
| M11-Caso-04 | 0.185061851873016 |
| M11-Caso-03 | 0.149238827185185 |
| M11-Caso-02 | 0.099086592622222 |

**Escenario A: respuestas 200, 400, 404 y timeout.** Se interpuso un proxy temporal en la red Docker de integración. El primer PATCH se reenvió a FastAPI y recibió 200; el segundo recibió un 400 simulado; el tercero, un 404 simulado; el cuarto provocó un timeout de 30 segundos desde la perspectiva de n8n. `clasificación` generó, respectivamente, `riesgo_actualizado`, `estado_cambiado`, `shipment_inexistente` y `resultado_incierto`. El nodo `detener_por_error` recibió el ID del cuarto Shipment y detuvo la ejecución. El registro del proxy contiene exactamente cuatro PATCH: los casos 03 y 02 no recibieron PATCH posteriores.

**Limitación del timeout A.** El proxy introdujo la demora antes de reenviar el cuarto PATCH a FastAPI. La prueba demuestra que n8n produjo el timeout reconocido por el adaptador y que WF2 detuvo el ciclo; no demuestra el caso de una actualización ya confirmada por FastAPI cuyo 200 se pierde o llega después del timeout. No se debe interpretar como evidencia de rollback o de ausencia de persistencia en ese escenario.

**Escenario B: 200 con identificador ajeno.** En otra ejecución, el proxy recibió el PATCH del caso 01 y devolvió HTTP 200 con el ID del caso 06. `clasificación` produjo `error_de_contrato`, `accion: detener`, conservó el ID solicitado y registró el código HTTP 200. `detener_por_error` detuvo la ejecución. La auditoría específica de M-11-B confirmó un único PATCH recibido por el proxy y cero PATCH posteriores: los otros cinco Shipments no fueron enviados.

**Alcance y conservación de evidencia.** Los escenarios 400, 404, timeout y 200 con ID ajeno fueron inyectados por el proxy, no devueltos por FastAPI. El GET y los seis PATCH de la ejecución positiva sí utilizaron FastAPI real y la persistencia real de PostgreSQL. El manifiesto y los registros saneados del proxy se conservaron temporalmente bajo `/tmp/wf2-m11-manifest.json` y `/tmp/wf2-m11-proxy/` (`requests-M11-A.jsonl` y `requests-M11-B.jsonl`); no están versionados en Git y pueden desaparecer al limpiar el entorno. La evidencia corresponde a las ejecuciones observadas en esta instancia y no sustituye la auditoría de la exportación final mediante M-23 ni demuestra R-END, exclusión entre ejecuciones o preparación para producción.


**Integración M-12: secuencialidad del bucle en n8n (2027-01-01, America/Bogota; registros del proxy en UTC 2027-01-02).**

**Entorno y preparación.** Workflow `WF2-CargoFlow-F3b` en n8n Self Hosted 2.34.4, inactivo y ejecutado manualmente. FastAPI y PostgreSQL en el proyecto Docker `cargoflow-wf2-integration`. El GET real devolvía seis Shipments `in_transit`; el proxy temporal seleccionó los primeros cinco y conservó el orden original, sin borrar ni modificar el sexto registro. El GET y los PATCH pasaron por el proxy. Este utilizó `ThreadingHTTPServer`, capaz de atender peticiones concurrentes, y reenvió los PATCH al backend real.

**Resultado funcional.** El GET a través del proxy respondió HTTP 200 con cinco Shipments. El resumen de n8n fue `recibidos: 5`, `omitidos: 0`, `patch_intentados: 5`, `actualizados: 5`. Los cinco PATCH recibieron HTTP 200.

**Orden y secuencialidad.** El orden de los PATCH coincidió exactamente con el orden de los cinco identificadores devueltos por el GET:

| Orden | Shipment ID | HTTP | Duración observada |
|---:|---|---:|---:|
| 1 | `20346c35-a36b-4c5f-8469-7d04473c24ee` | 200 | 135,02 ms |
| 2 | `49b5605e-e3e3-5b38-9859-101abdbf0654` | 200 | 15,11 ms |
| 3 | `3370d333-167f-5655-b3f1-679195409e5e` | 200 | 158,61 ms |
| 4 | `2f79f61d-9761-590d-9f2d-f40e9920567b` | 200 | 26,00 ms |
| 5 | `8c35fca1-283c-5b4f-bc4c-db98c69be4ac` | 200 | 12,73 ms |

El registro contiene 12 eventos: inicio y fin del GET, e inicio y fin de cada uno de los cinco PATCH. Se compararon las marcas `monotonic_ns` de cada petición: el inicio de cada PATCH fue posterior o igual al fin del PATCH anterior. No se observó solapamiento. Al ser un proxy multihilo, el resultado no depende de que el servidor de prueba serialice por sí mismo las peticiones.

**Veredicto.** `M-12` superada: cinco Shipments procesados en el mismo orden de la lista, cinco respuestas HTTP 200 y ninguna petición iniciada antes de finalizar la anterior.

**Evidencia y conservación.** El registro está conservado en `automation/wf2/test-support/evidence/M-12/requests-M12.jsonl`. Su SHA-256 es `c69528ce99ca449b320bed02f77b52d88798b623289e30a8eb2b83f348784355`. El código auxiliar del proxy se conserva en `automation/wf2/test-support/m12-sequential-proxy.py`, SHA-256 `28af260289ffbed40ab253161d0ecd4e2e863ad3df7743010c12abb50220ec3d`. Tras la prueba, las URL de ambos HTTP Request se restauraron al backend y el contenedor temporal fue retirado.

**Alcance.** La prueba acredita la secuencialidad dentro de esta ejecución controlada. No demuestra exclusión entre dos ejecuciones simultáneas de WF2, ni sustituye las pruebas restantes, la demostración de R-END o la auditoría de la exportación final mediante `M-23`.

**Decisiones de F3a.** El detalle y el efecto de cada una están en «Estado de las decisiones de F3a» del spec.
- Definidas como contrato, sin cerrar y con su validación en n8n pendiente (el spec indica las pruebas de cada una): el reconocimiento estructural de lo que entrega un HTTP Request; el valor `no_reconocido` (el código de F2b ya lo clasifica; su oráculo y sus pruebas no lo cubren; para el `PATCH` queda sujeto a `F3a-P4`); `ECONNREFUSED` como `comunicacion`; `Response Format: Text` con respuesta completa; los nodos Code en el modo «una vez para todos los ítems»; la correlación por vinculación de ítems; el nodo «resumen»; la garantía mínima; la prueba de un 503 real y la identidad del entorno. Los tres criterios de cierre están definidos y son documentales.
- **R-END está definido como requisito, no como garantía:** ninguna ejecución puede terminar como correcta sin un único resumen válido, y no hay un mecanismo demostrado que lo impida en todos los casos.
- Decidida por el autor: `F3a-P1`, ubicación del adaptador, opción B (`automation/wf2/wf2-n8n-adapters.js`). El archivo existe en el worktree y contiene la implementación de los adaptadores. La validación de su integración se documenta por separado.
- Decidida por el autor: `F3a-P2`, `On Error: Continue` en los dos HTTP Request, con una única salida principal conectada al adaptador y `Always Output Data` desactivado. Se apoya en la sonda `M-02`, con las limitaciones anteriores.
- Decidida por el autor: `F3a-P5`, ubicación de las pruebas nuevas sin n8n: `automation/wf2/tests-n8n/`, fuera de `automation/wf2/tests/`. La carpeta existe y contiene seis archivos de pruebas.
- Bloquea el cierre de F3b y la preparación para producción, pero no el inicio de F3b: `F3a-P3`, mecanismo preventivo de R-END. Además, `F3a-P6` no bloquea el inicio, pero debe quedar decidida y documentada, con su evidencia, antes de declarar F3b cerrada. El ajuste `Always Output Data` de los HTTP Request ya quedó fijado como desactivado por `F3a-P2`, y `F3a-P3` no lo reabre. Para `F3a-P3` se recomienda una guardia desde el Schedule Trigger; no detecta dos ejecuciones de «resumen» ni un contenido inválido, así que no basta por sí sola. Se investigó añadir `$node["resumen"].runIndex === 0`: detecta las repeticiones en la prueba sintética, pero depende de una propiedad no documentada y no está adoptada.
- Otras pendientes: `F3a-P4` (recomendado no cambiar F2b); `F3a-P6`, propiedades verificadas de la exportación.
- También bloquean la producción: `F3a-P7` (vigilancia de R-END), `F3a-P8` (exclusión entre ejecuciones) y `F3a-P9` (límite de espera de bloqueo del `PATCH` de riesgo).

**Pruebas nuevas sin n8n (`automation/wf2/tests-n8n/`).** La carpeta existe y contiene seis archivos: `referencia.test.js`, `validacion.test.js`, `calculo.test.js`, `clasificacion.test.js`, `resumen.test.js` y `composicion.test.js`. Se ejecutó `node --test automation/wf2/tests-n8n/*.test.js` en el entorno local del autor, con Node.js v24.19.0: **78 pruebas aprobadas, 0 fallidas**. La batería cubre los adaptadores, la composición y los comportamientos definidos en esos tests; no sustituye las pruebas de integración M-01 a M-24 en n8n. Las 811 pruebas históricas de F2b y su huella permanecen intactas.

**Qué sigue pendiente.**
- F3b sigue en curso y no se declara cerrada. Existe un borrador del workflow en n8n 2.34.4, inactivo; los adaptadores y su composición están implementados y la batería local registra 78 pruebas aprobadas. `M-01`, `M-11` y `M-12` están superadas; `M-02` conserva un registro incompleto. `M-03` a `M-10` y `M-13` a `M-24` siguen pendientes. La exportación final y su auditoría mediante `M-23` también siguen pendientes. Los resultados de `M-11` y `M-12` se documentan en sus respectivos apartados.
- Completar el registro de `M-02`, incluidas las estructuras que entrega n8n 2.34.4 y los conteos de invocaciones y estados finales.
- Las pruebas previas a la producción `P-01` a `P-04`.
- La demostración de R-END en n8n (`M-03` y `M-10`). `M-02` aporta evidencia sobre el HTTP Request y su configuración, pero no demuestra R-END. También siguen pendientes un mecanismo para los casos que la guardia candidata no detecta y las decisiones de F3a listadas arriba.
- La integración con FastAPI y PostgreSQL tiene evidencia funcional parcial: `M-11` verificó un GET real, seis PATCH reales con respuesta 200 y la persistencia de los seis scores; también se probaron escenarios controlados de 400, 404, timeout e identificador ajeno mediante un proxy temporal. `M-12` verificó cinco PATCH reenviados al backend real, en el orden del GET y sin solapamiento, mediante un proxy multihilo. Estas pruebas no sustituyen las restantes pruebas de integración ni la auditoría de la exportación final mediante `M-23`.
- La exclusión entre ejecuciones sigue pendiente y es bloqueante para producción.
- La versión de Node.js del entorno de las pruebas de F2b no se considera equivalente a la de n8n.
