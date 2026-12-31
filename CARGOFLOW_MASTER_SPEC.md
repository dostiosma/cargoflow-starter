# CargoFlow — Documento Maestro y Arquitectura

**Versión:** 0.3 · **Estado:** Sprint 0, arquitectura revisada · **Propósito:** proyecto de portafolio para aplicar a una vacante de desarrollador en XCargo (última milla, Colombia)

Este documento es la única fuente de verdad del proyecto. Cualquier cambio de arquitectura, modelo de datos o contrato de API se actualiza aquí primero, antes que en el código.

---

## 1. Visión

CargoFlow es una plataforma de gestión logística: pedidos, envíos, vehículos, conductores y estados de entrega, con asignación automática y alertas de retraso.

No es un ejercicio abstracto — XCargo opera exactamente este tipo de sistema todos los días: reparto de última milla para e-commerce en Colombia, con flota propia y conductores en ruta. El objetivo de CargoFlow es demostrar que puedes construir y explicar, de punta a punta, la misma clase de sistema que ellos operan.

---

## 2. Alcance

La vacante pide: Frontend, Backend, SQL/NoSQL, GitHub, Docker, Python, Node.js, Flutter. CargoFlow los toca todos — pero no todos al mismo nivel de profundidad. Esa es una decisión deliberada, no un recorte.

### 2.1 Núcleo — dominio profundo, debes poder explicar cada línea sin el documento delante
- Backend: FastAPI + PostgreSQL + SQLAlchemy + JWT
- Frontend: React + TypeScript (dashboard administrativo)
- Docker + Docker Compose
- Git/GitHub (branching, PRs, commits convencionales)

### 2.2 Alcance reducido pero real — funcional, deliberadamente más pequeño que "producción"
- **Flutter**: app de conductor con 4 pantallas (login, ruta del día, detalle de envío, confirmar entrega). Sin evidencia fotográfica ni GPS en el MVP.
- **n8n**: WF1 y WF2 en el MVP; WF3 está definido pero permanece inactivo y fuera del MVP (sección 9). No es un "centro de automatización" completo.
- **Node.js**: un único servicio WebSocket para actualizar el dashboard en tiempo real. Nada más vive ahí.
- **Redis (NoSQL)**: cachea y publica el estado en vivo de los envíos. No es una segunda base de datos "porque la vacante lo pide" — tiene un trabajo concreto (sección 8).

### 2.3 Fuera de alcance del MVP — roadmap, no recorte
- Score de retraso con aprendizaje automático real (el MVP usa una fórmula simple basada en reglas — sección 6)
- Evidencia fotográfica y GPS en la app del conductor
- Tracking público para el cliente final
- Multi-tenant (varias empresas en la misma instancia)
- Integración real con Google Maps (coordenadas fijas/simuladas en el MVP)

Saber explicar *por qué* algo quedó fuera es tan valioso en la entrevista como lo que sí se construyó.

---

## 3. Usuarios y casos de uso

**Admin/operador** (React): crea pedidos, ve el estado de la flota, consulta reportes.
**Conductor** (Flutter): ve su ruta del día, actualiza el estado de una entrega.

Casos de uso principales:
1. Crear un pedido.
2. n8n asigna automáticamente vehículo y conductor disponibles.
3. El conductor ve su ruta y marca una entrega como completada.
4. El dashboard se actualiza en tiempo real (Node.js/WebSocket) cuando cambia un estado.
5. n8n detecta riesgo de retraso y genera una alerta.
6. El admin consulta el reporte de operación del día.

---

## 4. Arquitectura

```
┌─────────────┐     ┌──────────────┐
│  React Web  │     │   Flutter    │
│  (Admin)    │     │  (Conductor) │
└──────┬──────┘     └──────┬───────┘
       │                   │
       └─────────┬─────────┘
                  │ REST + JWT
                  ▼
           ┌─────────────┐
           │   FastAPI   │
           │  Core API   │
           └──────┬──────┘
                   │
     ┌─────────────┼─────────────┬─────────────┐
     ▼             ▼             ▼             ▼
┌──────────┐  ┌─────────┐  ┌──────────┐  ┌──────────┐
│PostgreSQL│  │  Redis  │  │ Node.js  │  │   n8n    │
│  datos   │  │ estado  │  │WebSocket │  │automa-   │
│          │  │en vivo  │  │ server   │  │tización  │
└──────────┘  └─────────┘  └──────────┘  └──────────┘
```

FastAPI es el único dueño de PostgreSQL y de la lógica de negocio, con la única excepción de los cálculos y las reglas de automatización que este documento delega de forma expresa a n8n (más abajo). Node.js y n8n nunca escriben directamente en la base de datos — hablan con FastAPI por su API REST, igual que React y Flutter. Eso evita que dos sistemas distintos dejen los datos inconsistentes.

**Responsabilidades.**
- FastAPI controla la persistencia, PostgreSQL, las transacciones, la autorización, la selección de recursos (vehículos y conductores, sección 6) y las transiciones de estado, y publica los eventos de la sección 8.
- n8n ejecuta exclusivamente los cálculos y las reglas de automatización que este documento le delega de forma expresa. Hoy son el cálculo de `delay_risk_score` y la validación de los datos de entrada de WF2 (secciones 6 y 9). Esa responsabilidad de WF2 se mantiene: no pasa a FastAPI.
- n8n no duplica reglas reservadas a FastAPI, no selecciona vehículos ni conductores, no modifica directamente la base de datos y no publica eventos directamente.

---

## 5. Stack y justificación

| Tecnología | Por qué |
|---|---|
| FastAPI | Tipado con Pydantic, documentación OpenAPI automática, async nativo |
| PostgreSQL | El dominio es fuertemente relacional (pedido → envío → vehículo/conductor); necesita joins y transacciones reales |
| React + TypeScript | Tipado en frontend, ecosistema maduro para dashboards |
| Redis | NoSQL con un trabajo concreto: cache y pub/sub del estado en vivo de los envíos |
| Node.js | Un único propósito (WebSocket), separado del core para no mezclar responsabilidades |
| Flutter | Una sola base de código para la app del conductor |
| n8n | Automatización visual — demuestra entender procesos de negocio, no solo escribir código |
| Docker Compose | Entorno reproducible con un comando |
| GitHub Actions | CI simple: tests + build en cada push |

### Decisiones descartadas (para la entrevista)
- **¿Django/Flask en vez de FastAPI?** Más boilerplate para el mismo resultado; FastAPI da documentación automática gratis.
- **¿MongoDB como base principal?** El dominio necesita relaciones e integridad referencial fuerte; NoSQL puro complicaría los reportes.
- **¿Microservicios completos?** Complejidad operativa injustificada para un MVP de portafolio. Node.js se separa solo donde aporta valor real.

---

## 6. Modelo de datos

**users**

| Campo | Tipo | Notas |
|---|---|---|
| id | UUID | PK |
| email | string | único |
| password_hash | string | bcrypt |
| role | enum | admin / driver |
| created_at | timestamp | |

**drivers**

| Campo | Tipo | Notas |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK → users, único (1 User → 1 Driver) |
| name | string | |
| phone | string | |
| vehicle_id | UUID | FK → vehicles, nullable |
| status | enum | available / busy / offline |

**vehicles**

| Campo | Tipo | Notas |
|---|---|---|
| id | UUID | PK |
| plate | string | |
| type | enum | motocarro / van / bicicleta |
| capacity_kg | int | |
| status | enum | available / in_use / maintenance |

**orders**

| Campo | Tipo | Notas |
|---|---|---|
| id | UUID | PK |
| customer_name | string | |
| origin_address | string | |
| destination_address | string | |
| priority | enum | normal / high / critical |
| status | enum | pending / assigned / in_transit / delivered / cancelled |
| created_at | timestamp | No nulo en la base de datos (NOT NULL). Lo asigna FastAPI al crear el pedido, dentro del punto de serialización de la cola y con el reloj de PostgreSQL en UTC; el cliente no lo envía y ningún valor puede fijarse antes de ese punto (sección 6, «Cola de pendientes y garantía FIFO»). El orden de `GET /api/shipments` depende de este campo (sección 7) |

**shipments**

| Campo | Tipo | Notas |
|---|---|---|
| id | UUID | PK |
| order_id | UUID | FK → orders, único (1 Order → 1 Shipment) |
| vehicle_id | UUID | FK → vehicles, nullable hasta asignar |
| driver_id | UUID | FK → drivers, nullable hasta asignar |
| assigned_at | timestamp | nullable hasta asignar; se fija atómicamente junto con vehicle_id/driver_id |
| estimated_delivery | timestamp | nullable hasta asignar; ver "ETA operacional" más abajo |
| actual_delivery | timestamp | nullable; se fija al llegar a un estado terminal |
| status | enum | igual que orders.status; Shipment es la fuente de verdad operacional — ver "Máquina de estados operacional" más abajo |
| delay_risk_score | float | 0–1, calculado por n8n y persistido por FastAPI (sección 9); vuelve a `null` al salir de `in_transit` |

### Máquina de estados operacional

`Shipment` es la fuente de verdad del progreso operacional. Los cambios operacionales del Shipment se reflejan en `Order.status`; los cambios manuales de `Order` no controlan el progreso operacional del Shipment.

Transiciones válidas:
- `pending → assigned`: únicamente mediante `POST /api/shipments/{id}/assign` (sección 7), y solo para el siguiente de la cola de pendientes (ver «Cola de pendientes y garantía FIFO», más abajo).
- `assigned → in_transit → delivered`: mediante `PATCH /api/shipments/{id}/status` (Flutter).
- `pending / assigned / in_transit → cancelled`: mediante `PATCH /api/orders/{id}/status` (cancelación administrativa). La cancelación se propaga al Shipment y libera los recursos asignados, dentro de la misma transacción. Si el Shipment está `pending`, antes de cancelar se verifica que `vehicle_id`, `driver_id`, `assigned_at` y `estimated_delivery` sean nulos; si alguno no lo es, la cancelación se rechaza con 500 sin modificar nada (ver «Cancelación de un Shipment `pending` con datos de asignación», más abajo). La cancelación desde `assigned` e `in_transit` no cambia.
- `delivered` y `cancelled` son estados terminales.

Al asignar (`POST /api/shipments/{id}/assign`, idempotente — si el Shipment ya no está `pending`, no modifica nada; si está `pending` y no es el siguiente de la cola, responde 409 sin modificar nada; si está `pending` con `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` ya fijados, responde 500 sin modificar nada (ver «Cola de pendientes y garantía FIFO», más abajo); respuestas en la sección 7):
- `Shipment.status = assigned`, junto con `vehicle_id`, `driver_id` y `assigned_at`, se fijan atómicamente.
- `Vehicle.status = in_use`, `Driver.status = busy`.
- Un driver no puede tener más de un shipment activo simultáneamente.

Al llegar a un estado terminal (`delivered` o `cancelled`):
- `Vehicle.status = available`, `Driver.status = available`.
- `actual_delivery` se fija.
- `delay_risk_score` vuelve a `null`.

### Cola de pendientes y garantía FIFO

**Cola y orden.** La cola de pendientes es el conjunto de Shipments en `pending`. Su orden es `orders.created_at` ascendente y, como desempate, `shipments.id` ascendente; la prioridad (`priority`) no altera el orden. El siguiente es el primero de la cola.

**Garantía.** Ninguna asignación adelanta a un Shipment anterior que siga `pending`, sea cual sea el cliente que la solicite: WF1 desde el Webhook o desde el Cron, un admin u otro cliente autorizado. Solo FastAPI impone la garantía; ningún cliente puede saltarse la cola y n8n no la reimplementa. Con FIFO estricto solo un Shipment es elegible a la vez, así que las asignaciones son secuenciales por definición.

**Operaciones sobre la cola.**

| Operación | Efecto sobre la cola | Punto de serialización |
|---|---|---|
| Crear pedido y Shipment (`POST /api/orders`) | Añade un Shipment al final | Sí: se toma antes de generar `created_at` y se mantiene hasta el commit |
| Asignar (`POST /api/shipments/{id}/assign`) | Retira un Shipment (`pending → assigned`) | Sí: se toma antes de cualquier bloqueo de fila y se mantiene hasta el commit |
| Cancelar un pedido cuyo Shipment está `pending` (`PATCH /api/orders/{id}/status`) | Retira un Shipment (`pending → cancelled`), salvo que tenga datos de asignación: entonces responde 500, no retira nada y el Shipment sigue en la cola | No |
| Resto de transiciones (`assigned → in_transit → delivered`, cancelación de Shipments que no están `pending`, riesgo) | Ninguno: no afectan a `pending` | No |

No existe otra operación que añada Shipments a `pending` ni que los retire de él: `pending` solo se abandona por asignación o por cancelación, y `PATCH /api/shipments/{id}/status` no admite `pending` como estado de origen. Cancelar no toma el punto de serialización porque solo retira Shipments y retirar nunca adelanta a nadie: la comprobación del siguiente lee estado confirmado, de modo que una cancelación sin confirmar deja a los posteriores en espera (409) y una confirmada los hace elegibles.

**Punto de serialización.** Es una única exclusión mutua de PostgreSQL, de ámbito de transacción, con una clave fija reservada para la cola de pendientes. Crear pedido y asignar la toman antes de cualquier bloqueo de fila y la mantienen hasta confirmar o revertir la transacción; la liberación es automática. Se implementa con un bloqueo consultivo de transacción de PostgreSQL (`pg_advisory_xact_lock`), con estas condiciones:
- Se adquiere en la misma sesión y transacción de PostgreSQL (la misma conexión) en la que se ejecutan después todas las lecturas y escrituras de la operación, hasta su commit o rollback. No se usa el bloqueo consultivo de sesión.
- La clave es una constante de la aplicación, no se deriva de datos del cliente y ningún otro código la usa.
- Ninguna lectura que decida la operación (existencia, estado del Shipment, posición en la cola, disponibilidad de recursos) se hace antes de adquirirlo ni se reutiliza de un objeto cargado antes: cada una se ejecuta en una sentencia posterior a la adquisición.
- No existe otra vía que cree Shipments `pending` ni que los saque de `pending` (tabla anterior). Los scripts o datos de prueba que insertan pedidos directamente en PostgreSQL no pasan por el mecanismo y quedan fuera de la garantía.

**Límites de espera y de duración.** Una transacción detenida mientras mantiene el punto bloquearía toda creación de pedidos y toda asignación, así que están acotados tanto la espera por el punto como el tiempo que se lo retiene. Son límites distintos y ninguno sustituye al otro:
- **Espera por un bloqueo.** `lock_timeout` de PostgreSQL limita cada intento de adquirir un bloqueo (el punto de serialización o la fila de un Shipment). No limita la duración total de la petición, no se acumula entre adquisiciones consecutivas y no limita el tiempo durante el cual una transacción retiene un bloqueo ya adquirido.
- **Duración mientras se retiene el punto.** La acotan `statement_timeout` (cada sentencia, incluidas las esperas de bloqueo dentro de ella) e `idle_in_transaction_session_timeout` (el tiempo entre sentencias con la transacción abierta, por ejemplo un cliente detenido), ambos distintos de cero y fijados para la transacción que toma el punto (por ejemplo con `SET LOCAL`) o para el rol. Ninguno acota por sí solo una cadena de sentencias, pero la asignación y la creación de pedido ejecutan, desde que adquieren el punto hasta el commit, como máximo un número fijo N de sentencias que no depende de los datos, sin bucles ni reintentos dentro de la transacción: la retención total queda acotada por N × (`statement_timeout` + `idle_in_transaction_session_timeout`). Si la versión de PostgreSQL incluye `transaction_timeout` (PostgreSQL 17 o posterior), además se fija ese límite para la duración total de la transacción. Si es menor o igual que `statement_timeout` o que `idle_in_transaction_session_timeout`, PostgreSQL deja sin efecto el más largo de ellos (documentación de PostgreSQL 17) y la duración total queda acotada por `transaction_timeout`, sin depender de N. El proyecto declara PostgreSQL 16 (`postgres:16` en `docker-compose.yml`), que no lo incluye, por lo que este contrato no depende de él; la versión real se comprueba (`SHOW server_version`) y se registra en el README.
- **Alcance de la cota.** La cota protege la duración de la transacción y la retención de bloqueos en PostgreSQL, bajo las condiciones anteriores (N fijo y ambos límites distintos de cero, o `transaction_timeout`). No garantiza por sí sola la duración total de la petición HTTP de FastAPI ni que n8n reciba una respuesta antes de agotar su propio timeout: PostgreSQL puede terminar una sesión y liberar sus bloqueos mientras FastAPI todavía ejecuta código Python o espera otra operación, y puede confirmar una transacción cuya respuesta HTTP se pierda después. Por eso un timeout o un error de comunicación en n8n es un resultado incierto: no se interpreta como que la operación falló ni como que se ejecutó, WF1 no lo reintenta y el siguiente ciclo del Cron consulta de nuevo el estado real de los pendientes (sección 9).
- **Valores.** Este documento no fija valores numéricos: los elige el operador y se escriben en el README. Las pruebas de la sección 14 usan los mismos parámetros que la aplicación, con valores reducidos solo en la prueba. Se recomienda que la cota N × (`statement_timeout` + `idle_in_transaction_session_timeout`) sea menor que el timeout con que WF1 espera la respuesta de la asignación, porque así es menos probable que n8n abandone la espera antes de que la operación termine; es una recomendación de configuración, no una garantía («Alcance de la cota»).
- **Si se agota un límite.** Con `lock_timeout`, la operación no ha escrito nada (la espera ocurre antes de escribir). Con `statement_timeout` o `idle_in_transaction_session_timeout`, la transacción se revierte antes del commit. En ambos casos no se publica ningún evento (los eventos y el aviso a n8n se emiten después del commit), `POST /api/orders` no crea el pedido ni programa el aviso, y, si FastAPI llega a responder, la respuesta es 500, que n8n clasifica como fallo (sección 9). Un fallo durante el propio commit es un resultado incierto, como un error de comunicación: no se supone el estado. No se usa 503: está reservado a la identidad de servicio deshabilitada (sección 10.4). El punto se libera al terminar la transacción (commit, rollback o sesión terminada) y la publicación de eventos y el aviso a n8n ocurren después, sin prolongarlo.

**Por qué este mecanismo.** FIFO exige que comprobar «soy el siguiente» y asignar ocurran sin que nada pueda cambiar la cola entre ambos pasos, incluidas inserciones que todavía no existen como filas:
- Bloquear solo el Shipment solicitado (lo que hace hoy la asignación) no basta: otra transacción puede asignar o insertar otro Shipment sin tocar esa fila.
- Bloquear la fila del primer pendiente no basta: no cubre las inserciones concurrentes.
- `SKIP LOCKED` sobre la cola está prohibido: saltaría un Shipment anterior bloqueado y dejaría pasar a uno posterior.
- `SERIALIZABLE` exige reintentos por conflictos de serialización y cambia el aislamiento de todo el sistema; no se elige.
- `LOCK TABLE` sobre `shipments` bloquearía también escrituras ajenas a la cola (tránsito, entrega, riesgo).
- Una fila o tabla centinela con `SELECT … FOR UPDATE` equivale al bloqueo consultivo, pero exige esquema y migración sin aportar más garantía.
- El bloqueo consultivo de transacción funciona entre varias instancias de FastAPI (a diferencia de un candado en memoria), se libera siempre al terminar la transacción (a diferencia del bloqueo de sesión, que con un pool de conexiones podría filtrarse) y no requiere cambios de esquema.

**Orden de bloqueos.** Punto de serialización → Shipment → Order, Vehicle y Driver. Crear pedido y asignar toman el punto antes de cualquier bloqueo de fila. Las demás operaciones sobre un Shipment (cancelar, cambiar su estado, actualizar su riesgo) bloquean primero el Shipment y nunca esperan el punto. Por eso ninguna espera del punto puede cerrar un ciclo. Entre filas, todas las operaciones bloquean primero el Shipment, el Order solo se bloquea con su Shipment ya bloqueado y `assign` elige Vehicle y Driver con `SKIP LOCKED`, de modo que no espera por ellos. Mientras se espera la fila de un Shipment con el punto tomado (por ejemplo, una cancelación en curso del mismo Shipment), las demás creaciones y asignaciones esperan: la espera está acotada («Límites de espera y de duración»).

**Comprobación y asignación.** Dentro del punto de serialización y con el Shipment solicitado bloqueado, `POST /api/shipments/{id}/assign` comprueba en este orden: existencia, idempotencia, inconsistencia de datos (más abajo), posición en la cola y disponibilidad de recursos, y asigna en la misma transacción (resultados en la sección 7). La posición se comprueba comparando el Shipment con el primero de la cola de pendientes, leído con una consulta propia ejecutada después de adquirir el punto; la cola incluye todos los Shipments `pending`, también los que tienen una inconsistencia de datos. La garantía requiere que cada consulta que decide la operación se ejecute con una instantánea posterior a la obtención del punto de serialización: es el comportamiento del aislamiento READ COMMITTED, el valor por defecto de PostgreSQL, que el proyecto no cambia; modificarlo exige revisar este contrato.

**Recursos.** `SKIP LOCKED` solo puede usarse para elegir vehículo y conductor, nunca para elegir qué Shipment se asigna. Como las asignaciones pasan una a una por el punto de serialización, ya no se solapan entre sí: `SKIP LOCKED` sobre los recursos queda como protección frente a otras escrituras (cancelar, entregar, cambiar la disponibilidad de un vehículo).

**Shipment `pending` con datos de asignación.** `vehicle_id`, `driver_id` y `assigned_at` se fijan atómicamente junto con `status = assigned`, y `estimated_delivery` se fija en el momento de la asignación (`assigned_at` + 4 horas, «ETA operacional») y es nulo hasta entonces (tabla `shipments`), así que un Shipment `pending` con cualquiera de los cuatro no nulo (basta uno) es una inconsistencia de datos que ninguna operación de este documento produce. El criterio cubre los datos que escribe la asignación; `actual_delivery` y `delay_risk_score` los escriben transiciones posteriores (estado terminal e `in_transit`) y no forman parte de él. No es idempotencia: no hay una asignación completa que devolver y continuar la cola como si la hubiera. `POST /api/shipments/{id}/assign` sobre ese Shipment responde 500 (sección 7), antes de comprobar su posición: no modifica nada, no publica eventos, no responde `assignment_created` y FastAPI registra la inconsistencia en su log con el id del Shipment y los campos no nulos. El Shipment sigue `pending` y por eso permanece en la cola: los posteriores reciben 409 (FIFO no se relaja para saltarse una anomalía) y la cola queda detenida hasta que se corrijan los datos.

**Cancelación de un Shipment `pending` con datos de asignación.** `PATCH /api/orders/{id}/status` con `{"status": "cancelled"}` libera, al llegar al estado terminal, el vehículo y el conductor que el Shipment referencia («Máquina de estados operacional»). Si el Shipment está `pending` y tiene `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` no nulos (basta uno; es la misma inconsistencia de datos de la asignación, descrita arriba), esos recursos podrían estar en uso por otro Shipment activo y liberarlos los dejaría `available` mientras ese Shipment los usa. Por eso, con el Shipment ya bloqueado y antes de bloquear el Order o de aplicar el estado terminal, la cancelación de un Shipment `pending` verifica que los cuatro campos sean nulos:
- Si los cuatro son nulos, la cancelación se comporta como se describe en «Máquina de estados operacional».
- Si alguno no es nulo, responde 500 (inconsistencia interna de datos) y revierte la transacción: no modifica el Shipment ni el Order, no modifica ni libera ningún vehículo ni conductor, no invoca el estado terminal, no publica ningún evento y no intenta reparar los datos. FastAPI registra un error en su log con el id del Shipment y los nombres de los campos no nulos. El Shipment sigue `pending` y permanece en la cola.
- La verificación solo aplica a Shipments `pending` y solo cuando se pide cancelar. No cambia la cancelación desde `assigned` e `in_transit` (en ellos esos campos están fijados por diseño), ni el orden de los demás resultados de la ruta (sección 7). No toma el punto de serialización y no altera el orden de bloqueos.
- Un 500 de este tipo requiere investigación y reparación manual de los datos: este documento no define ninguna reparación automática.

**Corrección de un Shipment inconsistente.** Este documento no define ninguna reparación automática y no la propone. Cancelar el pedido no es una reparación segura por sí sola, y por eso la cancelación de un Shipment `pending` con datos de asignación se rechaza («Cancelación de un Shipment `pending` con datos de asignación»): la cancelación libera los recursos que el Shipment referencia («Máquina de estados operacional») y el vehículo o el conductor referenciados podrían estar referenciados también por otro Shipment activo (`assigned` o `in_transit`), con lo que quedarían marcados como disponibles mientras ese Shipment los usa. Antes de cualquier corrección se verifican las referencias de `vehicle_id` y `driver_id` contra los demás Shipments, y el tratamiento se decide y se documenta aquí antes de aplicarse.

**Generación de `orders.created_at`.** Se fija dentro del punto de serialización, después de adquirirlo y antes del commit. Se toma del reloj de PostgreSQL en el momento de la sentencia (`clock_timestamp()`), no del inicio de la transacción (`now()` o `CURRENT_TIMESTAMP`, anterior a la espera del punto: una transacción que empezó antes pero obtiene el punto después recibiría una fecha menor que la de un pedido ya confirmado), y se expresa en UTC de forma explícita, sin depender de la zona horaria de la sesión. El valor es el mayor entre ese instante y el mayor `orders.created_at` existente más la unidad mínima que representa la columna (un microsegundo con la precisión por defecto de `timestamp`), de modo que es estrictamente mayor que cualquier valor anterior aunque el reloj retroceda. Así el orden por `created_at` coincide con el orden de confirmación de los pedidos. Un valor asignado antes de adquirir el punto de serialización (por ejemplo, el valor por defecto que el ORM calcula al hacer flush antes del commit) no es válido: dos pedidos podrían confirmarse en orden inverso a su `created_at`, y una asignación podría adelantar a un pedido que se confirma después con una fecha anterior. El cliente no puede enviar `created_at`. Los pedidos existentes conservan su `created_at` almacenado; no se reescribe ni se inventa ninguna fecha (sección 7, «Orden de `GET /api/shipments` — requisito de datos»). Un `created_at` futuro ya existente hace que los pedidos nuevos se encadenen detrás de él con fechas posteriores al instante real, y los pedidos creados con el mecanismo anterior pueden conservar inversiones de orden respecto de su confirmación: ninguno se corrige y la cola se ordena siempre por el valor almacenado.

**Consulta informativa.** Ordenar `GET /api/shipments` no garantiza FIFO por sí solo: es informativo. La comprobación que impone la garantía es la de `POST /api/shipments/{id}/assign` dentro del punto de serialización.

**Si el Shipment no es el siguiente.** `POST /api/shipments/{id}/assign` sobre un Shipment `pending` que no es el siguiente responde 409 (sección 7): no modifica Shipment, Order, Vehicle ni Driver, no publica eventos y no genera `assignment_created: true`.

**Limitaciones aceptadas del MVP.** (1) Crear pedido y asignar quedan serializados globalmente: su rendimiento está limitado por una sola cola de espera. (2) Un Shipment en la cabecera de la cola que falla de forma persistente (un 5xx, una inconsistencia de datos o la falta prolongada de recursos) detiene la asignación de todos los posteriores hasta que se corrija: FIFO estricto no los salta, y la corrección de una inconsistencia de datos es manual y no está definida («Corrección de un Shipment inconsistente»); tampoco se puede retirar de la cola cancelando su pedido mientras la inconsistencia persista (500, «Cancelación de un Shipment `pending` con datos de asignación»). (3) Mientras haya pendientes anteriores, el Shipment recién creado no se asigna desde el aviso (409) y espera al Cron (sección 9), sin SLA. (4) Las inversiones históricas de `created_at` y los valores futuros ya existentes no se corrigen.

**Entorno de pruebas.** SQLite no tiene el bloqueo consultivo ni el reloj de PostgreSQL: allí el bloqueo no se toma y solo se prueba la lógica de posición, de 409 y de inconsistencia. La garantía de concurrencia y la generación de `created_at` se validan únicamente contra PostgreSQL (sección 14); como fuera de PostgreSQL el bloqueo se omite, una prueba que lo elimine debe fallar contra PostgreSQL.

### ETA operacional (`estimated_delivery`)

`estimated_delivery` se fija en el momento de la asignación, no al crear el pedido: `estimated_delivery = assigned_at + 4 horas`, igual para las tres prioridades — `priority` no modifica `estimated_delivery`.

Las 4 horas son una decisión de diseño del MVP, no una estimación logística real (sin distancia, tráfico ni ruta real — ver sección 2.3).

**Fórmula del MVP para `delay_risk_score`** (regla simple, no ML — y así se presenta en la entrevista). Calculada por n8n (WF2, sección 9), persistida por FastAPI vía `PATCH /api/shipments/{id}/risk`:

```
risk_crudo = (tiempo_transcurrido / tiempo_estimado) * 0.8
           + (1 si priority == "critical" sino 0) * 0.2

delay_risk_score = min(1.0, risk_crudo)
```

`tiempo_transcurrido` y `tiempo_estimado` se miden desde `assigned_at` (ver "ETA operacional"):
- `tiempo_transcurrido = instante_de_referencia − assigned_at`, donde el instante de referencia es el que WF2 captura una sola vez al comienzo de cada ejecución (sección 9, «Reloj»).
- `tiempo_estimado = estimated_delivery − assigned_at`. Deriva de los dos timestamps que recibe WF2: el código no lo sustituye por una constante de 4 horas. Con los datos que escribe la asignación vale 4 horas («ETA operacional»), que es el valor de los ejemplos de la sección 14.

La fórmula del MVP no cambia. El componente temporal domina la fórmula; `priority == "critical"` adelanta la alerta, no la reemplaza. Alerta cuando `delay_risk_score > 0.7` (sección 9): la comparación se aplica al valor enviado y persistido, es decir, al score ya normalizado («Cálculo exacto»).

**Cálculo exacto.** WF2 calcula el score sin aritmética de coma flotante intermedia, para que un valor que matemáticamente es 0.7 no se convierta en 0.7000000000000001 por su representación binaria y provoque una alerta incorrecta:
1. Los instantes y las duraciones son enteros de microsegundos (`BigInt` en JavaScript), con los microsegundos exactos de las fechas recibidas (sección 9, «Gramática de fechas de WF2»). El instante de referencia es `Date.now()` (milisegundos) multiplicado por 1000.
2. Con `E = tiempo_transcurrido`, `T = tiempo_estimado` (siempre `T > 0`: lo garantiza la condición 2 de «Datos válidos para el cálculo de WF2») y `c = 1` si `priority == "critical"` y `c = 0` en otro caso, `risk_crudo = (4·E + c·T) / (5·T)`, porque 0.8 = 4/5 y 0.2 = 1/5.
3. Si `4·E + c·T ≥ 5·T`, el score es 1.0 (`min(1.0, risk_crudo)`).
4. En otro caso, con `N = 4·E + c·T` y `D = 5·T`, el score se redondea a 15 posiciones decimales con redondeo half-up en aritmética entera, `q = (2·N·10^15 + D) ÷ (2·D)` (división entera), y es el decimal `q / 10^15`. Ese decimal se convierte a número JSON a partir de su texto, no mediante una división en coma flotante.
5. Las pruebas comparan los scores con tolerancia absoluta de 1e-9 (sección 14); el contrato no exige igualdad binaria exacta.

`delay_risk_score` solo se actualiza mientras el Shipment está en `in_transit`: `PATCH /api/shipments/{id}/risk` responde 400 en cualquier otro estado (contrato completo en la sección 7).

### Día operativo

Los timestamps se almacenan en UTC. El **día operativo** es el día calendario de la zona horaria `America/Bogota`: va de las 00:00 (inclusive) a las 00:00 del día siguiente (exclusive) en esa zona, y sus límites se convierten a UTC para compararlos con los timestamps almacenados. El **día operativo en curso** es el que contiene el instante de la consulta.

Es la definición de "día" del spec: cualquier regla que hable "del día" la referencia en lugar de redefinirla.

### Convención temporal de las columnas `timestamp`

Las columnas de fecha y hora de este modelo (`timestamp` en las tablas anteriores) son `timestamp without time zone`: no guardan zona horaria. Contrato del MVP que el backend debe garantizar. Este documento no afirma que ya esté implementado: su cumplimiento se comprueba con las pruebas de la sección 14.
- **Escritura.** Cada valor se almacena como UTC sin zona. El backend normaliza antes de persistir: un valor con zona se convierte a UTC y se le quita la zona; un valor sin zona se toma como UTC. La normalización no depende de la zona horaria de la sesión de PostgreSQL ni de la del servidor. Vale para toda columna `timestamp` que la aplicación escribe (por ejemplo `created_at`, `orders.created_at`, `assigned_at`, `estimated_delivery` y `actual_delivery`), incluidos los valores por defecto que genera la aplicación.
- **Lectura.** Todo valor leído se interpreta como UTC, nunca en la zona local del servidor, del navegador ni de n8n. Las respuestas nuevas de FastAPI llevan el designador UTC explícito `Z`, según la regla de serialización de esta sección. Como compatibilidad con datos heredados o fuentes externas, cualquier texto de fecha y hora sin designador de zona se interpreta como UTC. React, Flutter y n8n deben hacerlo de forma expresa: no deben depender de la interpretación local automática de su plataforma (JavaScript, por ejemplo, trata como hora local una fecha y hora sin zona). La gramática exacta que acepta n8n en WF2, más estricta que esta regla general, está en la sección 9 («Gramática de fechas de WF2»). La regla vale para toda respuesta que lleve fechas, incluida la ruta del conductor (`GET /api/drivers/{id}/shipments`: `assigned_at`, `estimated_delivery` y `actual_delivery`).
- **Presentación y precisión en React.** El contrato interno sigue siendo UTC: la presentación no cambia lo que devuelve la API ni lo que se almacena. React presenta todo timestamp que muestre en la zona `America/Bogota`, indicada de forma explícita al formatear (nunca la zona local implícita del navegador). La precisión interna y la visual son distintas e independientes:
  - **Precisión interna (milisegundos).** Al interpretar un texto de fecha y hora, React conserva la precisión de milisegundos de `Date` y descarta por truncamiento (no redondea) los dígitos de fracción de segundo posteriores al tercero (la API puede devolver hasta microsegundos). Todo cálculo con el instante usa esa precisión.
  - **Precisión visual (día o minuto).** Nunca se muestran segundos ni milisegundos, y los segundos y las fracciones no adelantan el minuto mostrado. `OrdersTable` (`created_at` del pedido) muestra solo el día, `DD/MM/AAAA`, y la etiqueta visible va en la cabecera de la columna: «Creado (Hora Colombia)». `OrderDetail` (`estimated_delivery` y `actual_delivery` del envío) muestra `DD/MM/AAAA HH:MM`, en formato de 24 horas, seguido de la etiqueta «(Hora Colombia)».
  - **Valores ausentes e inválidos.** Un valor `null` o ausente se muestra como `—`. Un texto que no es una fecha y hora válida se muestra como `Fecha inválida`, nunca como una fecha inventada.
- **Datos existentes y verificación previa.** Este documento no corrige automáticamente ningún valor ya almacenado. Antes de dar por implantada la convención se verifica la coherencia temporal de los datos existentes en cada base de datos (desarrollo, pruebas y la del entorno de entrega) y se registra el resultado en el README o en la descripción del cambio. La verificación separa tres clases de resultado:
  1. **Recuentos informativos** (no son anomalías por sí solos). El tipo y la precisión reales de cada columna `timestamp` y la zona horaria de la base de datos (`SHOW TimeZone`; para `orders.created_at` es el registro del paso 1 de la sección 7, «Orden de `GET /api/shipments` — requisito de datos», que aquí se extiende al resto de columnas). Y, por cada columna `timestamp`, cuántas filas tienen un valor posterior al instante de la verificación, expresado en UTC. `estimated_delivery` puede estar legítimamente en el futuro.
  2. **Inconsistencias temporales reales** (impiden dar por implantada la convención):
     - un valor posterior al instante de la verificación en `assigned_at`, en `actual_delivery` o en `created_at` de `users`, `vehicles` o `drivers`, porque registran hechos ya ocurridos;
     - asignación conjunta incumplida: un Shipment con `assigned_at` con valor y `estimated_delivery` nulo, o con `assigned_at` nulo y `estimated_delivery` con valor;
     - `orders.created_at` posterior a `assigned_at`;
     - `estimated_delivery` distinto de `assigned_at` más 4 horas (sección 6, «ETA operacional»), cuando ambos existen;
     - `assigned_at` posterior a `actual_delivery`, cuando ambos existen.
  3. **Excepciones que la sección 6 ya acepta** («Limitaciones aceptadas del MVP», punto 4): los valores futuros de `orders.created_at` y las inversiones históricas de su orden, y las filas que incumplen `orders.created_at` anterior o igual a `assigned_at` solo porque su `orders.created_at` es futuro. Se registran por separado, no impiden dar por implantada la convención y su tratamiento sigue siendo el que esa limitación define.

  Si hay alguna inconsistencia real, la convención no se da por implantada: no se corrige ningún dato, se reportan las filas afectadas y su tratamiento se decide y se documenta aquí antes de continuar. Una verificación que no se ha ejecutado no cuenta como coherencia verificada.
- **Serialización de las respuestas HTTP.** Toda propiedad de tipo `datetime` declarada en un esquema Pydantic utilizado como modelo de respuesta JSON de FastAPI se serializa como una cadena ISO 8601 / RFC 3339 que identifica explícitamente un instante UTC mediante el sufijo `Z`. El formato es uniforme en todos los esquemas de respuesta, sin formatos particulares por endpoint o esquema.
  - **Normalización.** Un `datetime` sin zona horaria (`naive`) se interpreta como UTC, de acuerdo con la convención temporal de esta sección. Un `datetime` con zona horaria (`aware`) se convierte al instante equivalente en UTC. Solo después de normalizar se representa con `Z`; nunca se añade `Z` a una hora local sin convertirla.
  - **Precisión.** Se conservan los seis dígitos de microsegundos disponibles en Python `datetime`. No se truncan ni redondean en la serialización del backend. Cuando los microsegundos son distintos de cero, la fracción serializada conserva sus seis dígitos; cuando son cero, se permite omitir la fracción.
  - **Valores nulos.** Una propiedad temporal nullable con valor `None` se serializa como JSON `null`, nunca como cadena `"null"` ni como una fecha artificial.
  - **Alcance.** La regla se aplica a todas las propiedades `datetime` de los esquemas de respuesta, incluidos `OrderOut`, `ShipmentOut`, `ShipmentListOut`, `DriverRouteShipmentOut` y `UserOut` cuando se utilice. Se aplica también cuando un mismo esquema responde en varias rutas. `ShipmentListOut` serializa sus fechas exactamente igual que `ShipmentOut`; su independencia como esquema y sus campos adicionales no cambian.
  - **Aislamiento.** La regla afecta exclusivamente a la serialización JSON de salida. No cambia los objetos `datetime` en memoria, la serialización Python de los modelos, los esquemas de entrada, los nombres o tipos de los campos, el almacenamiento en PostgreSQL, los tipos SQL ni la lógica de negocio.
  - **Contrato verificable.** La representación se comprueba sobre respuestas HTTP reales de FastAPI, no únicamente sobre la serialización aislada de un modelo. La cobertura exigida está en la sección 14.

### Convención de nombres
Backend, base de datos y el contrato de API JSON: **snake_case**, siempre. El frontend en React/TypeScript puede usar camelCase en su propio código interno, pero al hablar con la API respeta snake_case tal como está definido en la sección 7 — no hay traducción de campos entre capas. Esto evita el problema de `user_id` / `userId` / `idUser` conviviendo en el mismo sistema.

---

## 7. Contrato de API

| Método | Ruta | Descripción | Usado por |
|---|---|---|---|
| POST | /api/auth/login | Login, devuelve JWT | React, Flutter |
| GET | /health | Liveness público de infraestructura: responde `{"status": "ok"}` sin credenciales (contrato abajo) | Infraestructura (liveness) |
| GET | /api/auth/me | Contexto del usuario autenticado (contrato abajo) | Flutter |
| GET | /api/orders | Listar pedidos; solo admin (sección 10.2) | React |
| POST | /api/orders | Crear pedido (crea también su Shipment asociado, misma transacción y dentro del punto de serialización de la cola, sección 6; después del commit se programa el aviso a n8n definido en la sección 9); solo admin (sección 10.2) | React |
| GET | /api/orders/{id} | Detalle de pedido; solo admin (sección 10.2) | React |
| PATCH | /api/orders/{id}/status | Cancelación administrativa (ver "Máquina de estados operacional", sección 6); un Shipment `pending` con datos de asignación no se cancela y responde 500 (ver «`PATCH /api/orders/{id}/status` — cancelación y orden de resolución», más abajo); solo admin (sección 10.2) | React |
| GET | /api/shipments | Listar envíos (filtro opcional `?status=`), ordenados por antigüedad del pedido: `orders.created_at` ascendente y, como desempate, `shipments.id` ascendente (es el orden de la cola de pendientes de la sección 6; requisito de datos en «Orden de `GET /api/shipments` — requisito de datos», más abajo). Un usuario driver no puede listar envíos globales; la identidad de servicio de n8n solo puede consultar `status=pending` o `status=in_transit` (sección 10.2). Responde `list[ShipmentListOut]`; sus campos y las fechas están en «`GET /api/shipments` — respuesta», más abajo | React, n8n |
| GET | /api/shipments/{id} | Detalle de envío; un usuario driver solo accede a sus propios envíos (sección 10.2) | React, Flutter |
| POST | /api/shipments/{id}/assign | Asigna vehículo y conductor disponibles (idempotente; FastAPI decide la selección, n8n no la duplica); solo asigna el siguiente de la cola de pendientes y, si el Shipment no lo es, responde 409 (sección 6); la respuesta incluye `assignment_created` (sección 9); la pueden ejecutar admin y la identidad de servicio de n8n, no un usuario driver (sección 10.2); respuestas y códigos en «`POST /api/shipments/{id}/assign` — autorización y respuestas», más abajo | n8n |
| PATCH | /api/shipments/{id}/status | Actualizar estado (ej. "entregado"); la pueden ejecutar un admin, sobre cualquier envío, y el driver propietario del envío; no la identidad de servicio ni un driver ajeno (sección 10.2); respuestas y códigos en «`PATCH /api/shipments/{id}/status` — autorización y respuestas», más abajo | Flutter |
| PATCH | /api/shipments/{id}/risk | Persiste `delay_risk_score` calculado por n8n (sección 6 y 9) | n8n |
| GET | /api/vehicles | Listar vehículos; solo admin (sección 10.2) | React |
| PATCH | /api/vehicles/{id}/status | Cambiar disponibilidad manualmente (ej. `maintenance`); solo admin (sección 10.2). La asignación y la liberación de recursos no pasan por aquí: son responsabilidad transaccional de FastAPI (sección 6, "Máquina de estados operacional"); respuestas en «Rutas restringidas a admin — autorización y respuestas», más abajo | React |
| GET | /api/drivers | Listar conductores; solo admin (sección 10.2) | React |
| GET | /api/drivers/{id}/shipments | Ruta del día del conductor | Flutter |
| GET | /api/reports/daily | Métricas del día. Ruta aún no implementada. Autorización (sección 10.2): el admin es un consumidor autorizado (sección 3); la autorización del driver está por definir; la identidad de servicio de n8n no tiene permiso hoy, por lo que WF3 no puede activarse hasta que se documente una forma autorizada de consultar esta ruta (sección 9) | React, WF3 (stretch, inactivo y fuera del MVP: la ruta debe implementarse y su autorización definirse; sección 9) |

El aviso de pedido creado a n8n no es un endpoint de FastAPI: es una llamada saliente de FastAPI hacia n8n, definida en la sección 9.

La columna «Usado por» indica el cliente previsto de cada ruta, no un permiso; quién puede ejecutarla lo define la matriz de la sección 10.2. Un cliente previsto que no tiene permiso en esa matriz no puede ejecutar la ruta: hoy es el caso de WF3 (n8n) en `GET /api/reports/daily`. Esta columna no amplía la identidad de servicio ni añade operaciones a las cuatro de la sección 10.2.

Ningún chat/agente inventa un endpoint o campo que no esté en esta tabla. Si hace falta uno nuevo, se agrega aquí primero.

### Serialización común de fechas en respuestas

Todas las respuestas JSON de FastAPI que contengan propiedades de tipo `datetime` siguen la convención de serialización UTC explícita de la sección 6.

- Cada fecha no nula se devuelve como una cadena ISO 8601 / RFC 3339 con sufijo `Z`.
- Los offsets distintos de UTC se convierten al instante UTC equivalente antes de serializar.
- Los valores `datetime` sin zona se interpretan como UTC.
- Los microsegundos se conservan y los valores nulos siguen siendo JSON `null`.
- La regla es idéntica independientemente de la ruta, del esquema de respuesta o de si el endpoint devuelve un objeto o una lista.
- La representación JSON Schema de los campos temporales sigue siendo `type: string` y `format: date-time`; no se introduce ningún campo adicional ni se altera la estructura de OpenAPI.

La serialización común no modifica los contratos particulares de las rutas: nombres, presencia, obligatoriedad, nulabilidad y significado de los campos continúan definidos en sus respectivas respuestas.

Las rutas de documentación automática de FastAPI (`/docs`, `/redoc` y `/openapi.json`) no son endpoints de negocio: no figuran en esta tabla ni en la matriz de la sección 10.2, y este documento no define su exposición.

### `GET /health` — liveness público de infraestructura

Endpoint público de infraestructura: sirve para comprobar que el proceso de FastAPI está vivo (liveness). No es una operación de negocio ni de servicio.

- Respuesta: 200 con el cuerpo `{"status": "ok"}` y ningún otro campo.
- Es público (sección 10.2): no exige credencial y no evalúa `Authorization` ni `X-N8N-API-Key`. Ninguna credencial presente, válida, inválida o vacía, cambia el resultado, y la ruta no responde 401, 403 ni 503.
- No consulta la base de datos, Redis ni n8n: responde 200 aunque alguno no esté disponible. Comprueba que el proceso responde, no que sus dependencias funcionen (no es una comprobación de readiness).
- No amplía la identidad de servicio: sigue limitada a las cuatro operaciones de la sección 10.2, y `GET /health` no es una quinta (no necesita permiso porque es pública).

### `PATCH /api/orders/{id}/status` — cancelación y orden de resolución

Solo acepta `{"status": "cancelled"}`. Orden de resolución (se aplica el primer caso que corresponda; los casos 2 a 5 y 7 son el comportamiento ya existente y no cambian; el 1 incorpora el 403 de la sección 10.2 y el 6 es la validación definida en la sección 6, «Cancelación de un Shipment `pending` con datos de asignación»):

1. Autenticación y autorización: 401 si la autenticación es ausente o inválida; 403 si la identidad es válida pero no es admin, por ejemplo un usuario driver, exista o no el pedido (sección 10.4). Un valor de `status` que no pertenece al enum se rechaza con 422 en la validación de la petición; este documento no fija su orden respecto de 401 ni de 403.
2. Pedido inexistente: 404.
3. Pedido sin Shipment: 409.
4. `status` pedido distinto de `cancelled`: 400.
5. El Shipment está `delivered` o `cancelled`: 400.
6. El Shipment está `pending` y tiene `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` no nulos (basta uno): 500. Se revierte la transacción; no se modifica ni el Shipment ni el Order, no se modifica ni libera ningún vehículo ni conductor, no se publica ningún evento y no se repara nada. El log de FastAPI incluye el id del Shipment y los nombres de los campos no nulos. Requiere investigación y reparación manual.
7. Cancelación: 200 con el pedido. El Shipment pasa a `cancelled`, se liberan sus recursos, el Order pasa a `cancelled` en la misma transacción y se publica un único evento `status_changed` después del commit (sección 8). Es lo que ocurre con un Shipment `pending` con los cuatro campos nulos y con cualquier Shipment `assigned` o `in_transit`.

El texto `detail` del 500 no forma parte del contrato.

### Rutas restringidas a admin — autorización y respuestas

Solo un admin puede ejecutar `GET /api/orders`, `POST /api/orders`, `GET /api/orders/{id}`, `PATCH /api/orders/{id}/status`, `GET /api/vehicles`, `PATCH /api/vehicles/{id}/status` y `GET /api/drivers` (sección 10.2). Esta definición solo añade el control de identidad: no cambia sus cuerpos de petición, sus respuestas satisfactorias ni sus reglas de negocio (incluidos el orden de resolución de `PATCH /api/orders/{id}/status`, arriba, y los demás códigos ya definidos para estas operaciones), y no define qué valores de `status` acepta `PATCH /api/vehicles/{id}/status`.

Un usuario que no es admin (un usuario driver, con o sin Driver asociado, o un usuario cuyo rol no es `admin` ni `driver`) recibe 403 en estas siete operaciones. La identidad de servicio no tiene permiso en ninguna de ellas: son rutas humanas y su API key se ignora (sección 10.4), de modo que una API key sola produce 401. El rol se comprueba antes de la existencia del recurso: en las rutas con `{id}`, un usuario que no es admin recibe 403 exista o no el recurso, y el 404 solo lo ve un admin.

| Operación | Éxito | 401 | 403 | 404 (solo admin) | 422 |
|---|---|---|---|---|---|
| `GET /api/orders` | 200 | Sí | Sí | — | — |
| `POST /api/orders` | 201 | Sí | Sí | — | Cuerpo inválido |
| `GET /api/orders/{id}` | 200 | Sí | Sí | Pedido inexistente | `{id}` inválido |
| `PATCH /api/orders/{id}/status` | 200 (caso 7 del orden de resolución) | Sí | Sí | Pedido inexistente | `status` fuera del enum o `{id}` inválido |
| `GET /api/vehicles` | 200 | Sí | Sí | — | — |
| `PATCH /api/vehicles/{id}/status` | 200 | Sí | Sí | Vehículo inexistente | `{id}` o cuerpo inválido |
| `GET /api/drivers` | 200 | Sí | Sí | — | — |

- 401: credencial ausente o inválida.
- 403: identidad humana válida que no es admin.
- 422: su orden respecto de 401 y 403 no forma parte de este contrato (sección 10.4).
- Un 403 no tiene efectos: `POST /api/orders` no crea ningún pedido ni Shipment, no toma el punto de serialización de la cola ni programa el aviso a n8n; `PATCH /api/orders/{id}/status` no cancela nada, no libera ningún vehículo ni conductor y no publica ningún evento; `PATCH /api/vehicles/{id}/status` no modifica el vehículo.

### Orden de `GET /api/shipments` — requisito de datos

El orden por antigüedad presupone que todos los pedidos tienen `orders.created_at`; cómo se genera ese valor y cómo se garantiza el FIFO en las asignaciones está en la sección 6 («Cola de pendientes y garantía FIFO»). Antes de implementarlo se cumplen estos pasos, en este orden:

1. **Verificación de datos.** En cada base de datos (desarrollo, pruebas y la del entorno de entrega) se cuentan los pedidos con `created_at` nulo: `SELECT COUNT(*) FROM orders WHERE created_at IS NULL;`. El resultado esperado es 0 y se registra en el README o en la descripción del cambio. Se registran además el mayor `created_at` existente, el tipo y la precisión reales de la columna y la zona horaria de la base de datos (`SHOW TimeZone`); que el mayor valor sea posterior al instante de la verificación no impide el orden, pero se reporta y no se corrige (sección 6, «Generación de `orders.created_at`»).
2. **Si el recuento es 0**, `orders.created_at` pasa a ser NOT NULL en la base de datos mediante una migración SQL que se detiene sin modificar nada si encuentra filas con valor nulo. La restricción protege la base de datos frente a cualquier escritura; no obliga al cliente a enviar `created_at`.
3. **Si el recuento no es 0**, no se implementa el orden ni se impone la restricción. No se inventan, estiman ni sustituyen fechas (ni la fecha actual, ni la de otra tabla, ni un valor por defecto) y los pedidos afectados no se corrigen automáticamente: se detiene el trabajo, se reportan los pedidos afectados y su tratamiento se decide y se documenta aquí antes de continuar.
4. **Después de la restricción**, un pedido sin `created_at` no puede existir, de modo que este contrato no depende de cómo cada motor de base de datos ordena los valores nulos.

### `GET /api/shipments` — parámetro `status`

El parámetro `status` es opcional. Si está presente, debe aparecer una sola vez y su valor debe ser exactamente uno de los cinco valores del enum de `shipments.status` (sección 6), en minúsculas y sin espacios. Un `status` repetido (con el mismo valor, con valores distintos o con todos válidos) o con un valor desconocido, vacío, con mayúsculas o con espacios responde 422 en la validación de la petición. El resultado de un `status` repetido no depende de qué valor conserve el framework. Esto se aplica a un admin y a la identidad de servicio autenticados (para la identidad de servicio, ver además la sección 10.2); si la credencial está ausente o es inválida, o la identidad de servicio está deshabilitada, el orden entre este 422 y el 401 o el 503 resultante no forma parte de este contrato (sección 10.4).

### `GET /api/shipments` — respuesta

La respuesta es `list[ShipmentListOut]`. `ShipmentListOut` es un esquema propio de esta ruta, independiente de `ShipmentOut`: conserva los campos de `ShipmentOut` sin cambios de nombre, de tipo ni de significado y añade estos dos:

| Campo | Origen | Tipo | Notas |
|---|---|---|---|
| `assigned_at` | `Shipment.assigned_at` | timestamp \| null | `null` mientras el Shipment no está asignado (sección 6) |
| `priority` | `Order.priority` | `normal \| high \| critical` | Procede de `Order.priority`, del Order relacionado con el Shipment; no existe ni se añade `priority` en `shipments` (sección 6). No altera el orden de la lista |

`estimated_delivery` (`Shipment.estimated_delivery`, `null` hasta la asignación) se conserva. No se añade ningún otro campo del Order. El orden y el filtro `?status=` no cambian.

**Esquemas de respuesta.** `GET /api/shipments/{id}`, `PATCH /api/shipments/{id}/status` y `PATCH /api/shipments/{id}/risk` siguen devolviendo `ShipmentOut`. Su estructura, campos, tipos, presencia, nulabilidad y significado no cambian. La única modificación en la representación JSON de sus propiedades `datetime` es la aplicación de la convención UTC explícita de la sección 6.

`POST /api/shipments/{id}/assign` sigue devolviendo `ShipmentAssignResponse`, cuya estructura no cambia y que no contiene propiedades `datetime`. `GET /api/drivers/{id}/shipments` sigue devolviendo su esquema propio `DriverRouteShipmentOut`: conserva su estructura y aplica la serialización temporal común de la sección 6.

**Fechas.** `assigned_at`, `estimated_delivery` y `actual_delivery` son instantes UTC según la sección 6. Se serializan conforme a la convención común de respuestas HTTP, con sufijo `Z` para los valores no nulos y `null` para los ausentes. `ShipmentListOut` las serializa exactamente igual que `ShipmentOut`. React y n8n deben interpretar el designador de zona de forma correcta; no deben asumir una zona local ni aplicar una segunda conversión a UTC.

**Qué usa cada consumidor.**
- WF1, Webhook: no consulta esta ruta; recibe `order_id` y `shipment_id` en el aviso de pedido creado (sección 9).
- WF1, Cron (`?status=pending`): usa únicamente `id` (sección 9).
- WF2 (`?status=in_transit`): usa únicamente `id`, `assigned_at`, `estimated_delivery` y `priority` (sección 9): son los datos de la fórmula de `delay_risk_score` (sección 6) y el identificador con el que persiste el resultado. No depende de los demás campos. Solo calcula el riesgo de los Shipments que cumplen «Datos válidos para el cálculo de WF2» (sección 9).

### `POST /api/shipments/{id}/assign` — autorización y respuestas

Sin body: FastAPI selecciona el vehículo y el conductor disponibles (sección 6); el cliente, incluido n8n, no envía ni elige recursos.

Autorización (sección 10.2): admin y la identidad de servicio de n8n. Un usuario driver no puede realizar asignaciones administrativas y recibe 403. La combinación de credenciales y la precedencia de errores están en la sección 10.4.

**Orden de resolución.** Se aplica el primer caso que corresponda:

1. Autenticación y autorización: 401 o 403 (sección 10.4).
2. Shipment inexistente: 404.
3. Idempotencia: si el Shipment ya no está `pending`, 200 con `assignment_created: false`. Esta comprobación va antes que la de posición: un Shipment ya asignado, en tránsito, entregado o cancelado nunca recibe 409.
4. Inconsistencia de datos: si el Shipment está `pending` y tiene `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` no nulos (basta uno), 500 (sección 6, «Shipment `pending` con datos de asignación»). No es idempotencia y se comprueba antes que la posición.
5. Posición en la cola: si el Shipment está `pending`, sin datos de asignación, y no es el siguiente de la cola de pendientes (sección 6), 409.
6. Recursos: si es el siguiente y no hay vehículo disponible o no hay conductor disponible, 400. Un Shipment `pending` que no es el siguiente recibe 409 aunque tampoco haya recursos.
7. Asignación: 200 con `assignment_created: true`.

Los pasos 2 a 7 se ejecutan en una sola transacción, bajo el punto de serialización de la cola y con el Shipment bloqueado (sección 6).

Respuesta 200, con los campos `id`, `order_id`, `vehicle_id`, `driver_id`, `status` y `assignment_created`:

| Situación del Shipment | Resultado |
|---|---|
| `pending`, sin `vehicle_id` ni `driver_id`, es el siguiente de la cola y hay un vehículo y un conductor disponibles | 200 con `assignment_created: true`. Se asigna (sección 6) y FastAPI publica el evento `status_changed` después del commit |
| Ya no está `pending` (`assigned`, `in_transit`, `delivered` o `cancelled`) | 200 con `assignment_created: false`. No se modifica nada y no se publica ningún evento |

Por tanto, `assignment_created: false` nunca va acompañado de `status: pending`: un Shipment `pending` solo produce 200 con `assignment_created: true`, o 400, 409 o 500.

Otras respuestas:

| Código | Cuándo |
|---|---|
| 400 | El Shipment está `pending`, es el siguiente de la cola y no hay vehículo disponible o no hay conductor disponible. No se modifica nada: el Shipment sigue `pending`. Es el único 400 de esta ruta y n8n lo trata como falta de recursos, sin distinguir cuál falta |
| 401 | Autenticación ausente o inválida, o JWT y API key presentados a la vez (sección 10.4) |
| 403 | Identidad válida sin permiso para asignar (por ejemplo, un usuario driver) |
| 404 | Shipment inexistente |
| 409 | El Shipment está `pending`, sin datos de asignación, y no es el siguiente de la cola de pendientes (sección 6). No se modifica Shipment, Order, vehículo ni conductor, no se publica ningún evento y no hay `assignment_created: true` |
| 500 | Falla interna que no responde `assignment_created`: (a) el Shipment está `pending` y tiene `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` no nulos (inconsistencia de datos): no modifica nada ni publica eventos; (b) se agotó un límite de espera o de duración de la transacción (sección 6, «Límites de espera y de duración»): la transacción se revierte antes del commit y no se publica ningún evento; si el fallo ocurre durante el commit, el resultado es incierto, como un error de comunicación. n8n lo trata como fallo y no supone el estado del Shipment (sección 9). No es 503, reservado a la identidad de servicio deshabilitada (sección 10.4) |
| 503 | Se presenta solo `X-N8N-API-Key` y el servidor no tiene `N8N_API_KEY` configurada (sección 10.4) |

La respuesta incluye además `message`, un texto informativo para personas. No forma parte del contrato de decisión: su texto puede cambiar y ningún cliente, incluido n8n, decide a partir de él. n8n decide únicamente con el código HTTP y con `assignment_created`. Lo mismo vale para el texto `detail` de las respuestas de error, incluido el del 409.

### `PATCH /api/shipments/{id}/status` — autorización y respuestas

El cuerpo lleva el nuevo `status` (el estado destino); esta definición no cambia su formato. Autorización (sección 10.2): un admin, sobre cualquier Shipment, y un usuario driver, solo sobre un Shipment que le pertenece. La identidad de servicio no tiene permiso: es una ruta humana y su API key se ignora (sección 10.4).

**Propiedad.** Un Shipment pertenece al driver cuyo `Driver.id` es `shipments.driver_id`; el Driver de un usuario es el que tiene `drivers.user_id` igual al `User.id` del JWT (`drivers.user_id` es único, sección 6). La propiedad no depende del estado del Shipment. Un Shipment `pending` tiene `driver_id` nulo y no pertenece a ningún driver. Un usuario driver sin Driver asociado no tiene envíos propios y no puede modificar ninguno.

**Orden de resolución.** Se aplica el primer caso que corresponda (sección 10.4). La propiedad se comprueba antes que la existencia y que la validez de la transición, de modo que un driver nunca averigua si un envío ajeno existe ni en qué estado está:

1. Autenticación y autorización: 401 o 403 (sección 10.4). Un usuario driver recibe 403 si el Shipment es de otro conductor, no existe, es un Shipment `pending` sin conductor o el usuario no tiene Driver asociado: es el mismo 403 en los cuatro casos. Un usuario cuyo rol no es admin ni driver también recibe 403.
2. Shipment inexistente: 404 (solo lo ve un admin).
3. Transición no válida: 400. Las únicas transiciones de esta ruta son `assigned → in_transit` e `in_transit → delivered` (sección 6, «Máquina de estados operacional»); cualquier otra combinación responde 400 y no modifica nada.
4. Transición válida: 200 con `ShipmentOut`, con los efectos ya definidos en las secciones 6 y 8, que no cambian.

| Código | Cuándo |
|---|---|
| 200 | Transición válida (`ShipmentOut`) |
| 400 | Transición no válida, para quien ya pasó la autorización y la existencia |
| 401 | Credencial ausente o inválida; una API key sola se ignora y produce 401 |
| 403 | Identidad válida sin permiso: un usuario driver que no es propietario del envío, con envío inexistente o sin Driver asociado, o un rol que no es admin ni driver |
| 404 | Shipment inexistente (solo para un admin) |
| 422 | `status` fuera del enum o `{id}` inválido; su orden respecto de 401 y 403 no forma parte de este contrato (sección 10.4) |

Un 403 no modifica el Shipment, el Order, el vehículo ni el conductor y no publica ningún evento. La comprobación de propiedad no altera el orden de bloqueos de la sección 6.

### `PATCH /api/shipments/{id}/risk` — body y respuestas

Body (obligatorio):

```json
{
  "delay_risk_score": "float, 0–1"
}
```

`delay_risk_score` es obligatorio y debe ser un float dentro del rango 0–1, ambos extremos incluidos.

Solo se actualiza con el Shipment en `in_transit`:

| Estado del Shipment | Resultado |
|---|---|
| `in_transit` | Permitido — actualiza `delay_risk_score` |
| `pending` | 400 |
| `assigned` | 400 |
| `delivered` | 400 |
| `cancelled` | 400 |

Respuestas:

| Código | Cuándo |
|---|---|
| 200 | Shipment actualizado (`ShipmentOut`, que incluye `delay_risk_score`: `float \| null`). El cuerpo debe devolver el mismo `id` de la ruta y un `delay_risk_score` no nulo que coincida con el enviado, con tolerancia absoluta de 1e-9 |
| 400 | El Shipment no está en `in_transit` |
| 401 | Autenticación ausente o inválida, o JWT y API key presentados a la vez (sección 10.4) |
| 403 | Identidad humana válida: la ruta está reservada a la identidad de servicio de n8n (sección 10.4) |
| 404 | Shipment inexistente |
| 422 | Body inválido o `delay_risk_score` fuera del rango 0–1 |
| 503 | Se presenta solo `X-N8N-API-Key` y el servidor no tiene `N8N_API_KEY` configurada (sección 10.4) |

### `GET /api/auth/me` — respuesta

Devuelve el contexto del usuario autenticado (el del JWT), únicamente con estos campos:

```json
{
  "id": "UUID",
  "email": "string",
  "role": "admin | driver",
  "driver_id": "UUID | null"
}
```

- `id` es el `User.id` del usuario autenticado.
- `driver_id` es el `Driver.id` asociado al usuario (relación 1:1, sección 6), o `null` si el usuario no tiene Driver asociado.

El `{id}` de `GET /api/drivers/{id}/shipments` corresponde a `driver_id` (es decir, a `Driver.id`), no a `User.id`.

Respuestas:

| Código | Cuándo |
|---|---|
| 200 | Contexto del usuario autenticado |
| 401 | Autenticación ausente o inválida |
| 403 | Usuario autenticado cuyo rol no es `admin` ni `driver` (sección 10.4) |

### `GET /api/drivers/{id}/shipments` — ruta del conductor

`{id}` es el `Driver.id` (UUID), no el `User.id`.

La ruta incluye los Shipments con `driver_id = {id}` que sean:

1. **Activos**: en estado `assigned` o `in_transit`.
2. **Terminales** (`delivered` o `cancelled`) cuya `actual_delivery` cae dentro del día operativo en curso (sección 6).

No se filtra por estado dentro de esos dos grupos: un `cancelled` terminado durante el día permanece visible. No hay parámetro `?date=`.

Orden: `assigned_at` ascendente; desempate por `id` ascendente.

Cada elemento de la lista usa este esquema propio de la ruta (`ShipmentOut` no se reutiliza ni se modifica):

```json
{
  "id": "UUID",
  "status": "assigned | in_transit | delivered | cancelled",
  "assigned_at": "timestamp",
  "estimated_delivery": "timestamp",
  "actual_delivery": "timestamp | null",
  "order": {
    "customer_name": "string",
    "origin_address": "string",
    "destination_address": "string",
    "priority": "normal | high | critical"
  }
}
```

`id`, `status`, `assigned_at`, `estimated_delivery` y `actual_delivery` son los campos homónimos del Shipment (sección 6); `order` es un resumen mínimo del Order del Shipment con campos ya existentes (sección 6). No se incluyen otros campos.

**Fechas.** `assigned_at`, `estimated_delivery` y `actual_delivery` se serializan mediante la convención común de la sección 6: las fechas no nulas llevan sufijo `Z`, conservan sus microsegundos y los valores ausentes se representan como `null`.

Autorización:

| Usuario | Resultado |
|---|---|
| `admin` | Puede consultar cualquier Driver |
| `driver` | Solo su propio `driver_id` (el de `GET /api/auth/me`); otro `{id}` → 403 |
| Cualquier otro rol | 403 con cualquier `{id}`, sin heredar los permisos de `admin` (sección 10.4) |

La propiedad se comprueba antes de consultar si el Driver existe: un `driver` que pida un `{id}` ajeno recibe 403 exista o no ese Driver, por lo que el 404 solo se observa con rol `admin`. Un usuario `driver` sin Driver asociado no puede consultar ninguna ruta. El rol se comprueba antes que la propiedad y la existencia: un usuario cuyo rol no es `admin` ni `driver` recibe 403 con cualquier `{id}`, exista o no el Driver.

Respuestas:

| Código | Cuándo |
|---|---|
| 200 | Lista de la ruta; `[]` si el Driver existe y no tiene Shipments en la ruta |
| 401 | Autenticación ausente o inválida |
| 403 | Usuario `driver` consultando un `{id}` que no es el suyo, o usuario cuyo rol no es `admin` ni `driver` |
| 404 | Driver inexistente |
| 422 | `{id}` no es un UUID válido |

---

## 8. Eventos en tiempo real

Un solo canal: `shipment.status.changed`. Transporta dos tipos de evento, distinguidos por el campo `type`.

Payload cuando `type = "status_changed"`:

```json
{
  "type": "status_changed",
  "shipment_id": "UUID",
  "status": "pending | assigned | in_transit | delivered | cancelled"
}
```

Payload cuando `type = "risk_alert"` (solo se intenta publicar cuando `delay_risk_score > 0.7`, sección 6, después del commit y de forma best-effort: puede no publicarse y, cuando se publica, puede repetirse en ejecuciones sucesivas de WF2, sección 9):

```json
{
  "type": "risk_alert",
  "shipment_id": "UUID",
  "delay_risk_score": "float, 0–1"
}
```

```
FastAPI persiste el cambio (status o delay_risk_score)
        │
        ▼
Confirma en PostgreSQL (commit) — el evento nunca se publica antes del commit
        │
        ▼
Publica el evento correspondiente en Redis (pub/sub)
        │
        ▼
Node.js está suscrito, lo recibe
        │
        ▼
Node.js lo reenvía por WebSocket tal cual, sin interpretarlo ni modificarlo
        │
        ▼
React discrimina el `type` recibido antes de interpretarlo, y actualiza el dashboard sin recargar
```

---

## 9. Automatización (n8n)

WF1 y WF2 son los únicos workflows incluidos en el MVP. WF3 está expresamente fuera de su alcance y no forma parte de sus criterios de aceptación.

**WF1 — Asignación automática**
`Webhook (respuesta mediante Respond to Webhook) → validar credencial y payload → Respond to Webhook: 400 si el payload es inválido, 200 si es válido → solo tras el 200: POST /api/shipments/{id}/assign → registrar resultado`
`Cron cada 5 min → GET /api/shipments?status=pending → por cada Shipment: POST /api/shipments/{id}/assign → registrar resultado`
El primer disparador es el aviso de pedido creado que FastAPI envía a n8n (subsección «Aviso de pedido creado (FastAPI → n8n)», más abajo); el segundo es el Cron de la subsección «Recuperación de asignaciones pendientes (Cron de WF1)». Ambos usan la misma asignación y el mismo registro de resultado. Con la garantía FIFO de la sección 6, el Webhook solo consigue asignar de inmediato cuando el Shipment recién creado es el siguiente de la cola; si hay pendientes anteriores recibe 409 y la asignación corresponde al Cron.

**Registrar resultado (MVP).** Es lo que en este documento se llama «notificar»: no es una notificación externa. WF1 registra en su propia ejecución de n8n el resultado de cada llamada de asignación: el código HTTP y, en una respuesta 200, `assignment_created`, `id`, `vehicle_id` y `driver_id`. Solo un 200 válido con `assignment_created: true` y los datos de asignación esperados se registra como asignación nueva; los demás resultados (sin asignación nueva, falta de recursos, rechazo por la cola FIFO, anomalía, fallo, resultado incierto, error de contrato y resultado inesperado) se registran según la tabla de la subsección «Recuperación de asignaciones pendientes (Cron de WF1)». El spec no define canal, destinatario ni plantilla de notificación externa, y el Order no guarda datos de contacto del cliente (sección 6); un canal externo es una decisión futura que se documenta aquí antes de implementarse. El registro de n8n es un registro operativo, no una auditoría persistente (subsección «Registro de ejecuciones de n8n y conservación») ni la fuente de verdad: lo es el Shipment en FastAPI. FastAPI sigue siendo responsable de publicar `status_changed` (sección 8) después del commit de la asignación; n8n nunca publica eventos y no existe un endpoint que se lo permita.

**WF2 — Riesgo de retraso**
`Cron cada 15 min → GET /api/shipments?status=in_transit → n8n calcula delay_risk_score → PATCH /api/shipments/{id}/risk → FastAPI persiste, confirma (commit) y, si delay_risk_score > 0.7, intenta publicar el evento risk_alert después del commit, de forma best-effort (sección 8) — n8n nunca publica el evento directamente`
De cada elemento de la lista, WF2 usa únicamente `id`, `assigned_at`, `estimated_delivery` y `priority` (sección 7, «`GET /api/shipments` — respuesta»). Solo calcula el riesgo de los Shipments con datos válidos («Datos válidos para el cálculo de WF2», más abajo) y debe interpretar las fechas expresamente como UTC (sección 6), sin depender de la zona horaria local de n8n. Su política ante los errores de FastAPI está en «Errores de FastAPI en WF2», más abajo. El diseño de nodos, la gramática de fechas, la configuración de las llamadas HTTP, el registro y la concurrencia de WF2 están en las subsecciones «Arquitectura de WF2 en n8n», «Gramática de fechas de WF2», «Errores de FastAPI en WF2» y «Concurrencia de ejecuciones de WF2», más abajo.

**WF3 — Reporte diario** *(inactivo y fuera del MVP)*
`Cron 18:00 → GET /api/reports/daily → armar resumen → enviar por email`
Su implementación, si se aborda más adelante, requiere antes que se cumplan las tres condiciones siguientes: (1) `GET /api/reports/daily` está implementado en FastAPI; (2) se define su autenticación y autorización; y (3) se documenta qué identidad puede utilizarlo (la sección 10.2 no autoriza hoy a la identidad de servicio de n8n a usar esta ruta). Mientras tanto WF3 no se implementa, importa, activa ni ejecuta como workflow operativo y no se exporta («Exportaciones de workflows y configuración inicial de n8n»).

### Aviso de pedido creado (FastAPI → n8n)

Es una llamada HTTP saliente de FastAPI hacia n8n, no un endpoint de la sección 7. n8n la recibe en el nodo Webhook de WF1 y sigue sin escribir en PostgreSQL (sección 4).

**Cuándo.** `POST /api/orders` crea el Order y su Shipment en una misma transacción (sección 7). Solo después de confirmar el commit, FastAPI programa el envío del aviso con `BackgroundTasks`; nunca antes (misma regla que los eventos de la sección 8). La respuesta `201` no depende de la entrega del aviso: un fallo de comunicación no revierte la transacción ni modifica la respuesta.

**Destino.** `POST {N8N_WEBHOOK_URL}/order-created`. `N8N_WEBHOOK_URL` (variable de entorno existente) es la URL base de los webhooks de n8n. Si `N8N_WEBHOOK_URL` o `N8N_WEBHOOK_SECRET` (ver «Autenticación») están ausentes, vacías o contienen únicamente espacios en blanco, no se realiza la petición HTTP y se registra un warning que indica la variable faltante, sin revelar el valor del secreto.

**Cuerpo** (JSON, `snake_case`):

```json
{
  "order_id": "UUID",
  "shipment_id": "UUID"
}
```

Contiene exclusivamente esos dos campos: no hay campo `event` ni otros. `shipment_id` es el Shipment creado junto con el Order; WF1 lo usa como `{id}` en `POST /api/shipments/{id}/assign`. Si WF1 necesita más datos, los consulta a la API.

**Autenticación.** La llamada incluye la cabecera `X-Webhook-Secret` con el valor de la variable de entorno `N8N_WEBHOOK_SECRET`. El nodo Webhook de n8n la valida con una credencial Header Auth. El mismo secreto debe estar configurado en ambos lados (FastAPI y n8n). Esta autenticación protege solo la recepción del aviso; la autenticación de n8n hacia FastAPI es distinta: n8n envía `X-N8N-API-Key` con la credencial de servicio de la sección 10.1, y todas las llamadas de WF1 y WF2 a FastAPI la incluyen. Los dos secretos son independientes (sección 10.3).

**Entrega (MVP).** Best-effort: FastAPI realiza un único intento por cada creación de pedido, sin reintentos automáticos, y no existe Transactional Outbox. El spec no garantiza la entrega del aviso. La implementación de este envío (D9-B) deberá:

- utilizar un timeout HTTP finito (este documento no fija su valor);
- considerar respuesta exitosa cualquier respuesta 2xx de n8n;
- registrar en el log las respuestas no 2xx y los errores de comunicación;
- no alterar el `201` de `POST /api/orders` en ningún caso.

**Respuesta del Webhook.** El nodo Webhook de WF1 responde mediante el nodo Respond to Webhook, de modo que la respuesta se envía después de validar y la asignación continúa después de responder. Antes de responder, WF1 valida la recepción:

1. La credencial Header Auth («Autenticación»). Una credencial ausente o inválida la rechaza n8n con una respuesta no 2xx.
2. El payload: debe ser un objeto JSON con exactamente los campos `order_id` y `shipment_id`, ambos con formato UUID válido. Cualquier campo adicional invalida el payload.

Resultado de la validación del payload:

| Payload | Respuesta de WF1 | Continuación |
|---|---|---|
| Inválido: falta `order_id` o `shipment_id`, el cuerpo está vacío o no es JSON, el objeto contiene campos adicionales, o alguno de los dos valores no es un UUID válido | 400 (Respond to Webhook) | WF1 termina y no llama a FastAPI |
| Válido | 200 (Respond to Webhook) | La ejecución continúa con `POST /api/shipments/{id}/assign` después de responder; WF1 no espera a que termine la asignación para responder |

FastAPI registra las respuestas no 2xx en su log («Entrega (MVP)»); ante un 400, el Shipment, si existe, sigue `pending`. Si la llamada de asignación posterior al 200 no devuelve un 200 válido (por ejemplo 409, 404, 5xx, timeout o error de comunicación), se aplica la clasificación de «Recuperación de asignaciones pendientes (Cron de WF1)»: WF1 no la reintenta ni asume el estado del Shipment, y la recuperación corresponde al Cron, que solo consulta los Shipments que sigan `pending`. Como WF1 rechaza los campos adicionales, cualquier cambio del payload del aviso se documenta primero en «Aviso de pedido creado (FastAPI → n8n)» y se aplica a FastAPI y a WF1 en el mismo cambio.

**Verificación pendiente en n8n.** El comportamiento anterior es el contrato objetivo, no un hecho comprobado: su validación extremo a extremo está pendiente en la versión de n8n instalada. Antes de dar WF1 por cumplido se comprueba en esa versión, y se registran en el README de `automation/` la versión y el resultado, que:

- el nodo Webhook está configurado para responder mediante Respond to Webhook;
- una credencial inválida produce una respuesta no 2xx y no ejecuta el workflow;
- cada payload inválido de la tabla produce 400 y no llama a FastAPI, y se identifica quién responde ante un cuerpo que no es JSON (n8n antes de ejecutar el workflow o el nodo Respond to Webhook);
- un payload válido produce 200 y la asignación continúa después de responder, también cuando la asignación tarda más que el timeout del aviso.

**Recuperación.** Si el aviso no llega, el Shipment permanece en `pending`. WF1 recupera esas asignaciones con el Cron descrito en «Recuperación de asignaciones pendientes (Cron de WF1)», más abajo. Recuperar asignaciones no es lo mismo que garantizar notificaciones.

**Notificaciones duplicadas.** La idempotencia de `POST /api/shipments/{id}/assign` impide asignar dos veces el mismo Shipment, pero por sí sola no evita notificaciones duplicadas. Para distinguir una asignación nueva de una repetida, la respuesta de `POST /api/shipments/{id}/assign` incluye el campo `assignment_created`: `true` cuando esa petición crea una asignación nueva y `false` cuando esa petición no crea una asignación nueva. WF1 registrará una asignación nueva únicamente cuando sea `true`. Ese registro es, como máximo, una vez: si la ejecución que recibe `assignment_created: true` falla antes de registrarlo, o si se pierde su respuesta y la petición se repite (la repetición recibe `false`), el registro no se recupera, porque el Shipment ya no está `pending` y el Cron no lo vuelve a ver. El spec no garantiza la entrega de notificaciones ni la completitud del registro de n8n: el estado de la asignación está en el Shipment y su cambio se publica como `status_changed` (sección 8).

### Recuperación de asignaciones pendientes (Cron de WF1)

Un Shipment sigue en `pending` cuando el aviso no llega, cuando WF1 rechaza el aviso por un payload inválido, cuando `POST /api/shipments/{id}/assign` responde 400 por falta de recursos o cuando responde 409 porque el Shipment no es el siguiente de la cola. Si la llamada de asignación termina en 404, 5xx, timeout o error de comunicación, el spec no da por supuesto que el Shipment siga `pending` (clasificación más abajo). El Cron de WF1 reintenta las asignaciones pendientes y es el único mecanismo de recuperación del MVP; el aviso de pedido creado sigue siendo best-effort.

- **Frecuencia.** Cada 5 minutos. Es la configuración inicial del MVP, no un SLA: no promete un tiempo máximo entre la creación del pedido y su asignación.
- **Consulta.** `GET /api/shipments?status=pending` con `X-N8N-API-Key`. Es la única consulta del Cron: no lista vehículos ni conductores y no elige recursos (FastAPI decide, sección 7). La respuesta no tiene paginación ni límite: el Cron procesa la lista completa y solo usa `id`. Si la consulta falla (respuesta distinta de 200, timeout o error de comunicación) o el 200 no es una lista JSON de objetos con `id` (UUID válido), la pasada termina (la estructura inválida se registra como error de contrato) y se reintenta en la siguiente ejecución. Solo usa `id` (sección 7, «`GET /api/shipments` — respuesta»): no depende de ningún otro campo de cada elemento, incluido `order_id`; si el Cron necesitara contrastarlo, la consulta tendría que garantizarlo y se documentaría antes en la sección 7.
- **Orden.** FastAPI devuelve los pendientes por antigüedad del pedido: `orders.created_at` ascendente y, como desempate, `shipments.id` ascendente (sección 7, sujeto a su requisito de datos). FastAPI impone ese orden en cada asignación (sección 6): el Cron los procesa en ese orden y de forma secuencial, no lo reimplementa y no decide cuál es el siguiente.
- **Asignación.** Por cada Shipment, `POST /api/shipments/{id}/assign` con `X-N8N-API-Key`, y registra el resultado. La lógica del Cron decide únicamente con el código HTTP y con `assignment_created`; nunca con `message`. Con `assignment_created: false` no hace nada más: otro proceso ya lo asignó o el Shipment dejó de estar `pending`.
- **Resultado de cada llamada de asignación.** Cada llamada a `POST /api/shipments/{id}/assign` se clasifica así, y el resultado se registra en la ejecución de n8n (registro operativo, no una notificación externa ni una auditoría persistente):

  | Resultado de la llamada | Registro | Cron |
  |---|---|---|
  | 200 válido con `assignment_created: true` y los datos de asignación esperados | Asignación nueva | Continúa con el siguiente Shipment |
  | 200 válido con `assignment_created: false` | Sin asignación nueva | Continúa con el siguiente Shipment |
  | 200 con estructura inválida, campos obligatorios ausentes o de tipo incorrecto, `id` u `order_id` que no coinciden (según «Respuesta 200 válida»), `assignment_created: true` sin los datos de asignación esperados o `assignment_created: false` con `status: pending` | Error de contrato | Detiene la pasada |
  | 400 | Falta de recursos | Detiene la pasada, porque los Shipments siguientes tampoco podrían asignarse |
  | 401, 403 o 503 | Error de configuración o de autorización (sección 10.4) | Detiene la pasada |
  | 404 | Resultado inexistente (anomalía): el Shipment no existe y no hay asignación posible (la sección 7 no tiene un endpoint para eliminar Shipments) | Continúa con el siguiente Shipment |
  | 409 | Rechazo por la cola FIFO | Detiene la pasada |
  | 5xx distinto de 503 | Fallo: FastAPI respondió con un error y la asignación no se confirma; el spec no define el estado final del Shipment | Continúa con el siguiente Shipment |
  | Timeout o error de comunicación | Resultado incierto: no se sabe si FastAPI llegó a procesar la petición ni si PostgreSQL llegó a confirmarla; pudo asignar o no, aunque la respuesta no llegue | Continúa con el siguiente Shipment |
  | Cualquier otro código HTTP | Resultado inesperado | Detiene la pasada |

  **Respuesta 200 válida.** Es un objeto JSON con `id` y `order_id` (UUID válidos), `vehicle_id` y `driver_id` (UUID válido o `null`), `status` (uno de `pending`, `assigned`, `in_transit`, `delivered`, `cancelled`) y `assignment_created` (booleano), y cumple estas condiciones. (a) `id` es igual al `shipment_id` solicitado. (b) `order_id` solo se contrasta en el flujo que lo conoce: el Webhook recibe `order_id` y `shipment_id` en el aviso y exige que `order_id` sea igual al de la respuesta; el Cron solo usa el `id` de cada elemento de la lista («Consulta») y no conoce `order_id`, así que exige que sea un UUID válido pero no lo contrasta. (c) Los datos de asignación esperados para una asignación nueva son `assignment_created: true`, `status: assigned` y `vehicle_id` y `driver_id` no nulos. (d) `assignment_created: false` exige un `status` distinto de `pending`: un Shipment `pending` nunca produce `false` (sección 7), así que esa combinación es un error de contrato y no se interpreta como idempotencia. `message` no se valida ni se usa. La única condición para registrar una asignación nueva es un 200 válido con `assignment_created: true` y esos datos; ningún otro resultado, código ni cuerpo se interpreta como éxito.

  **409.** El Cron registra el resultado, detiene la pasada, no continúa con la lista anterior y no reintenta de inmediato: la cola puede haber cambiado, y la siguiente ejecución programada la consulta de nuevo con `GET /api/shipments?status=pending`.

  **Resultado inesperado.** Un código no contemplado (por ejemplo 201, 302, 405, 422 o 429) se registra como inesperado, no se interpreta como éxito, detiene la pasada y no se reintenta de inmediato.

  **Fallo, resultado incierto y 404.** En ningún caso se asume que el Shipment siga `pending` ni que haya quedado asignado. Que una respuesta no llegue no significa que la operación no se ejecutó: PostgreSQL pudo confirmar la transacción y perderse después la respuesta HTTP, o FastAPI pudo seguir procesando después de que n8n abandonara la espera; la cota de duración de la sección 6 protege la transacción y los bloqueos, no el tiempo de respuesta. La reconciliación es la siguiente pasada del Cron, y WF1 no reintenta de inmediato. Continuar con el siguiente Shipment no puede romper el FIFO, porque FastAPI lo impone en cada asignación: si el Shipment que falló sigue `pending`, la llamada del siguiente recibe 409 y la pasada se detiene; si ya fue asignado, el siguiente pasa a ser el primero y puede asignarse. La siguiente pasada consulta `GET /api/shipments?status=pending` y reintenta únicamente los Shipments que sigan `pending`: uno que ya no lo está no se reintenta, y una asignación completada durante un fallo o un resultado incierto no se registra como asignación nueva (el registro es, como máximo, una vez). Un 500 por inconsistencia de datos o por agotarse un límite de espera o de duración (sección 7) se registra como fallo, como cualquier otro 5xx: n8n no supone el estado del Shipment y, si este sigue `pending`, los posteriores reciben 409. Un Shipment en la cabecera de la cola que falla de forma persistente, o que tiene una inconsistencia de datos, detiene la asignación de todos los posteriores y n8n no lo resuelve: el fallo y el 409 se repiten en cada pasada hasta que se corrija la causa (limitación aceptada, sección 6).

  **Webhook.** Conserva el `order_id` y el `shipment_id` del aviso (validados antes de responder 200) y los usa para validar la respuesta de asignación. Hay un único intento por aviso. Con cualquiera de estos resultados, incluido el 409, WF1 registra el resultado, no registra asignación nueva salvo en el primer caso de la tabla, no reintenta (tampoco de inmediato) y finaliza el intento; la recuperación corresponde al Cron.
- **Concurrencia.** El Webhook y el Cron, o dos ejecuciones del Cron, pueden coincidir sobre el mismo Shipment. FastAPI serializa cada asignación con el punto de serialización de la cola y el bloqueo del Shipment (sección 6), así que solo una petición recibe `assignment_created: true`. n8n no añade bloqueos ni coordinación propios.
- **Reintentos.** WF1 no reintenta automáticamente la llamada de asignación (tampoco tras un 409 o un resultado inesperado): el reintento es la siguiente pasada del Cron, que no guarda una lista de fallos y consulta únicamente los Shipments que sigan `pending`.

### Arquitectura de WF2 en n8n

WF2 se construye con nodos de n8n de responsabilidades separadas:

| Nodo | Responsabilidad |
|---|---|
| Schedule Trigger | Dispara cada 15 minutos. |
| Code «referencia» | Captura el reloj una sola vez (`Date.now()`, convertido a microsegundos) al comienzo de la ejecución. Es el único punto donde se lee el reloj. |
| HTTP Request (`GET`) | Consulta `GET /api/shipments?status=in_transit`. |
| Code «validación» | Clasifica la respuesta del `GET`, valida la lista completa (contrato, `id` duplicados y datos) y entrega los Shipments válidos y los omitidos. |
| Loop Over Items | Procesa los Shipments válidos de forma secuencial, de uno en uno. |
| Code «cálculo» | Calcula `delay_risk_score` («Cálculo exacto», sección 6). |
| HTTP Request (`PATCH`) | Envía `PATCH /api/shipments/{id}/risk`. |
| Code «clasificación» | Clasifica la respuesta del `PATCH` según «Errores de FastAPI en WF2» y decide continuar o detener. |
| Code «resumen» | Ejecuta `resumir` sobre los resultados de una pasada que terminó sin detenerse y produce el `resumen` («Resumen de la pasada»). Se define en «Fase F3a de WF2: contrato de integración con n8n». |
| Stop And Error (o un mecanismo equivalente) | Termina la pasada con una ejecución fallida cuando la acción es detener. |

Reglas:
- Las llamadas HTTP las hacen exclusivamente los nodos HTTP Request, con la credencial Header Auth de n8n (`X-N8N-API-Key`, secciones 9 y 10.3). Un nodo Code nunca realiza HTTP, nunca accede a credenciales y no contiene secretos. n8n no accede a PostgreSQL (sección 4).
- Los nodos Code se limitan a capturar el reloj, validar, calcular, clasificar y resumir. Un fragmento de código no importa archivos: contiene todas las funciones auxiliares que usa.
- Los nodos que el cableado necesite además de los de la tabla (por ejemplo, un nodo condicional que conduzca la acción `detener` hacia Stop And Error, o la división de una lista en ítems para Loop Over Items) no contienen reglas de WF2 y no son fragmentos canónicos. Su existencia y su configuración se verifican al construir la exportación («Verificación pendiente de WF2 en n8n»); si cambian la tabla anterior, se documentan aquí antes de implementarse.
- No se envían `PATCH` en paralelo.
- **Reloj inyectado.** La lógica pura (validación, cálculo y clasificación) no lee el reloj: recibe el instante de referencia como parámetro, en microsegundos enteros, y ninguna de sus funciones llama a `Date.now()`. El único `Date.now()` de WF2 está en el nodo Code «referencia» y se invoca una sola vez por ejecución; su resultado, convertido a microsegundos, viaja a los demás nodos como dato («Reloj»).
- Un elemento de n8n es JSON y JSON no representa `BigInt`: los instantes y las duraciones en microsegundos viajan entre nodos como enteros decimales en cadena y cada nodo Code los convierte a `BigInt` («Verificación pendiente de WF2 en n8n»).
- **Fuente canónica.** La lógica de los nodos Code se mantiene, como fragmentos, en `automation/wf2/wf2-logic.js`. En la exportación JSON de WF2, cada nodo Code contiene el texto de su fragmento canónico compuesto con su adaptador a n8n, según «Composición del código de los nodos Code». Las pruebas extraen el código real de los nodos Code de la exportación, comprueban que coincide exactamente con esa composición y ejecutan el código extraído: no basta con probar una copia independiente. Un cambio de la lógica se hace en el fragmento canónico y se vuelve a exportar («Exportaciones de workflows y configuración inicial de n8n»). La estructura del archivo y los datos de entrada y de salida de cada fragmento están en «Contrato de datos de los fragmentos de WF2»; el alcance de la fase que implementa esa lógica, en «Fase F2b de WF2: lógica canónica aislada»; el contrato de integración con n8n, en «Fase F3a de WF2: contrato de integración con n8n».

### Contrato de datos de los fragmentos de WF2

Esta subsección define las estructuras de datos que circulan entre los nodos de WF2 y la entrada y la salida de cada fragmento canónico («Arquitectura de WF2 en n8n»). Es el contrato objetivo de la lógica. Cómo n8n entrega y recoge estos datos no está comprobado: los aspectos que dependen de n8n están enumerados en «Verificación pendiente de WF2 en n8n» y ninguna frase de esta subsección sobre el comportamiento de n8n se da por un hecho.

**Archivo canónico.** `automation/wf2/wf2-logic.js` contiene cuatro fragmentos, llamados `referencia`, `validacion`, `calculo` y `clasificacion`; qué fragmento usa cada nodo Code está en «Composición del código de los nodos Code». Cada fragmento va entre dos líneas de comentario, `// ==== FRAGMENTO <nombre> ====` y `// ==== FIN FRAGMENTO <nombre> ====`, y su texto es el comprendido entre ambas líneas, sin incluirlas. Un fragmento es autocontenido: declara todas las funciones que usa y no contiene `import`, `require` ni referencias a otro fragmento. Cada fragmento se evalúa por separado y en un contexto aislado; el archivo no está pensado para ejecutarse entero.

**Adaptación a n8n.** Los fragmentos de la fase F2b («Fase F2b de WF2: lógica canónica aislada») contienen solo la lógica de esta subsección: funciones de entrada que reciben y devuelven datos JSON, sin ninguna API de n8n (`$input`, `$json`, `$()` ni un `return` de nivel superior). El código que lee la entrada de un nodo Code y devuelve ítems de n8n depende de comportamientos que no están comprobados y no forma parte de F2b. Se incorpora al código del nodo cuando se verifique en la versión de n8n que se fije, sin cambiar las funciones de entrada ni los contratos de esta subsección («Fuente canónica»); su contrato y su ubicación están en «Fase F3a de WF2: contrato de integración con n8n». Mientras no se verifique, no se afirma que un fragmento se ejecute en n8n tal como está.

**Convenciones de datos.**
- Todo dato que circula entre fragmentos es JSON puro: objetos, listas, textos, números finitos, booleanos y `null`; nunca `BigInt`, `Date`, `undefined` ni `NaN`. Una función no modifica su entrada.
- Un **instante** es un entero de microsegundos desde 1970-01-01T00:00:00Z y una **duración** es un entero de microsegundos. Ambos viajan como cadena decimal: dígitos ASCII, sin signo `+`, sin ceros a la izquierda (salvo el propio `"0"`) y con `-` solo si son negativos. El rango de «Gramática de fechas de WF2» incluye instantes anteriores a 1970, que son negativos, y superiores a 2^53 − 1, que no se representan sin pérdida como número de JavaScript.
- Los nombres de las propiedades procedentes de la API se conservan en los datos tal como los devuelve FastAPI (`id`, `assigned_at`, `estimated_delivery` y `priority`). Para la actualización, el identificador del Shipment se utiliza en la ruta del `PATCH` y su body contiene únicamente `delay_risk_score`, conservando el nombre definido por el contrato de API. Los nombres propios de WF2 están en snake_case y sin acentos.
- Cada estructura de esta subsección es el contenido `json` de un ítem de n8n o una parte de él. Cómo n8n la transporta (un ítem por Shipment, lectura de la salida de otro nodo) es uno de los aspectos no comprobados de «Verificación pendiente de WF2 en n8n».
- Los campos `asignado_us` y `estimado_us` del Shipment válido terminan en `_us` porque contienen un instante ya interpretado y convertido a microsegundos, como cadena decimal con el formato de instante de esta lista: no contienen el texto de fecha que devolvió la API.

**Correspondencia entre la API y el Shipment válido.** `validar` construye cada Shipment válido a partir del elemento de la lista que devolvió la API, con esta correspondencia, y no copia ninguna otra propiedad del elemento (`referencia_us` no procede de la API: se copia de la entrada de `validar`):

| Propiedad de la API | Propiedad del Shipment válido | Transformación |
|---|---|---|
| `id` | `shipment_id` | Se conserva exactamente, con las mayúsculas y minúsculas recibidas |
| `assigned_at` | `asignado_us` | El texto de fecha se interpreta según «Gramática de fechas de WF2» y se convierte a microsegundos: cadena decimal del instante |
| `estimated_delivery` | `estimado_us` | Igual que `assigned_at` |
| `priority` | `priority` | Se conserva exactamente (`normal`, `high` o `critical`) |

**Llamada HTTP (`llamada`).** El resultado observado de un nodo HTTP Request tiene una de estas tres formas y no lleva cabeceras:
- `{ "tipo": "respuesta", "codigo_http": <entero>, "cuerpo": <valor JSON o texto> }`: se recibió una respuesta con ese código, cualquiera que sea. `cuerpo` es el cuerpo interpretado como JSON si lo es y, si no lo es, el texto recibido. Puede ser `null`, un número o un booleano; un cuerpo vacío es `""`.
- `{ "tipo": "fallo", "fallo": "timeout" }` o `{ "tipo": "fallo", "fallo": "comunicacion" }`: no hubo respuesta.
- `{ "tipo": "fallo", "fallo": "no_reconocido" }`: el nodo no entregó una respuesta ni un error que el adaptador reconozca («Adaptadores a n8n»). WF2 no puede afirmar nada sobre la petición ni atribuirle un código. Extensión de F3a. El código de las funciones de entrada de F2b ya clasifica así cualquier `fallo` que no sea `timeout` ni `comunicacion`; sus pruebas y su oráculo no cubren este valor («Errores de n8n y garantía mínima»).

**Registro (`registro`).** Resultado individual de la consulta, de la validación de un Shipment o de la actualización de un Shipment («Registro y estado de la ejecución»). Es un objeto con estas propiedades y ninguna otra. Ningún registro contiene secretos ni cabeceras (una `llamada` no las lleva).

| Propiedad | Tipo | Obligatoria | Valor |
|---|---|---|---|
| `etapa` | texto | sí | `consulta` (el resultado del `GET` y la validación de la lista), `validacion` (la omisión de un Shipment por sus datos) o `actualizacion` (el resultado de un `PATCH`) |
| `shipment_id` | texto | no | El `id` del Shipment, solo cuando el registro se refiere a un Shipment con `id` válido; si no existe, la propiedad no está |
| `categoria` | texto | sí | Exactamente uno de estos siete valores, que son los únicos admitidos: `riesgo_actualizado`, `omitido_por_datos`, `estado_cambiado`, `shipment_inexistente`, `error_de_contrato`, `resultado_incierto` y `resultado_inesperado`. `configuracion_o_autorizacion` es una categoría reservada y no es un valor admitido |
| `codigo_http` | entero | no | El código de la respuesta, solo cuando se recibió una respuesta; en un timeout, un error de comunicación o una omisión por datos, la propiedad no está |
| `motivo` | texto | sí | En una omisión por datos, exactamente uno de los cinco identificadores de «Datos válidos para el cálculo de WF2», párrafo «Orden de evaluación y condición registrada»; en los demás registros, un texto explicativo para el operador cuya redacción no es contrato |
| `accion` | texto | sí | `continuar`, `omitir` o `detener` |

**Resumen (`resumen`).** Resultado agregado de una pasada que terminó sin detenerse («Resumen de la pasada»). Es una estructura independiente del registro: no tiene `etapa`, `categoria`, `motivo` ni `accion`, no es un elemento de `registros` y no tiene que cumplir el esquema de un registro. Es un objeto con estas cuatro propiedades, todas obligatorias, y ninguna otra:

| Propiedad | Tipo | Valor |
|---|---|---|
| `recibidos` | entero | no negativo |
| `omitidos` | entero | no negativo |
| `patch_intentados` | entero | no negativo |
| `actualizados` | entero | no negativo |

**Categorías y acciones.** La clasificación de la consulta y la del `PATCH` son independientes. En ambas, las filas de las tablas de «Errores de FastAPI en WF2» conservan su acción; las tablas siguientes solo les asignan una categoría y razonan por qué.

*Consulta (`GET`).* F2a solo exige detenerse ante cualquier respuesta distinta de 200, sin distinguir códigos. Por eso la consulta tiene una clasificación propia y mínima, que no atribuye ningún diagnóstico que F2a no establezca:

| Resultado de la consulta | `categoria` | `accion` | Fundamento |
|---|---|---|---|
| 200 cuyo cuerpo no es una lista JSON de objetos, o con un elemento sin `id` válido, con `id` duplicados o con una propiedad exigida ausente | `error_de_contrato` | `detener` | Son las filas de error de contrato de la consulta en F2a |
| Cualquier respuesta con un código distinto de 200, incluidos 401, 403, 503 y 5xx | `resultado_inesperado` | `detener` | El contrato de la consulta solo prevé el 200 y F2a exige detenerse ante cualquier otro código sin definir un diagnóstico por código. No se atribuye a un 401, un 403 o un 503 un origen de configuración o de autorización, ni a un 5xx una incertidumbre: la consulta es una lectura y el código recibido queda en `codigo_http` |
| Timeout o error de comunicación | `resultado_incierto` | `detener` | No se obtuvo ninguna respuesta, así que WF2 no puede afirmar nada sobre la consulta. Al ser una lectura no hay ningún efecto que reconciliar: la categoría solo significa que no hubo una respuesta utilizable |
| Fallo `no_reconocido` | `resultado_inesperado` | `detener` | Definido en F3a: el nodo no entregó una respuesta ni un error reconocido, así que no se puede atribuir ni un código ni una incertidumbre de comunicación («Errores de n8n y garantía mínima») |

Un 200 con una lista válida no produce registro por sí mismo.

*Actualización (`PATCH`).* Conserva la clasificación de F2a:

| Resultado del `PATCH` | `categoria` | `accion` | Fundamento |
|---|---|---|---|
| 200 que cumple el «Contrato de la respuesta 200 del `PATCH`» | `riesgo_actualizado` | `continuar` | Éxito en F2a |
| 200 que incumple ese contrato | `error_de_contrato` | `detener` | Error de contrato en F2a |
| 400 | `estado_cambiado` | `continuar` | F2a: el Shipment ya no está `in_transit`; no es una anomalía de datos |
| 404 | `shipment_inexistente` | `continuar` | F2a: Shipment inexistente |
| 422 | `error_de_contrato` | `detener` | F2a: body inválido o `delay_risk_score` fuera de 0–1 |
| Timeout, error de comunicación o 5xx distinto de 503 | `resultado_incierto` | `detener` | F2a: WF2 no asume que el score quedó persistido ni que no |
| Fallo `no_reconocido` | `resultado_inesperado` | `detener` | Definido en F3a: el nodo no entregó una respuesta ni un error reconocido, así que no se puede atribuir un código ni un error de comunicación, ni afirmar que el score quedó persistido o que no (F3a-P4, «Errores de n8n y garantía mínima») |
| Cualquier otro código, incluidos 401, 403 y 503 | `resultado_inesperado` | `detener` | F2a: «cualquier otro código». F2a exige detenerse ante 401, 403 y 503 pero no les asigna categoría; este contrato no les atribuye un diagnóstico de configuración o de autorización que F2a no establece, y `codigo_http` conserva el código recibido |

Un Shipment omitido por sus datos produce un registro con `categoria` igual a `omitido_por_datos` y `accion` igual a `omitir` («Datos válidos para el cálculo de WF2»). «Cualquier otro código» comprende los 1xx, los 2xx distintos de 200, los 3xx, los 4xx que la tabla correspondiente no trata y un código entero fuera de 100 a 599.

**Categoría reservada.** `configuracion_o_autorizacion` («configuración o autorización» en «Registro y estado de la ejecución») es una categoría reservada: WF2 no la emite, ninguna fila de las tablas anteriores la asigna y por ahora no es un valor admitido de `registro.categoria`. Esto no cambia la clasificación de ningún código HTTP. Admitirla y asignarle algún resultado requiere una decisión documentada con fundamento y la actualización previa de este documento, incluida la enumeración de `categoria`.

**Captura del reloj y lógica pura.** `referencia()` es la única función de WF2 que lee el reloj: captura el instante de referencia una vez por pasada («Datos válidos para el cálculo de WF2», párrafo «Reloj»). El resto de las funciones es lógica pura: recibe ese instante como dato de entrada (`referencia_us`), no lee el reloj y da el mismo resultado ante la misma entrada. `validar` lo recibe en su entrada y `calcular` en cada Shipment válido (inyección del reloj), de modo que ambas se prueban con un instante fijo.

**Fragmentos: entrada y salida.** Las funciones de entrada son totales: ante cualquier valor JSON en las propiedades que proceden de FastAPI (un cuerpo que no es JSON, `null`, una lista, un texto, una propiedad con otro tipo) clasifican el resultado y no lanzan excepciones. `calcular` es la excepción: solo se llama con un Shipment válido y no repite la validación.

*Fragmento `referencia`: `referencia()`.*
- Entrada: ninguna (no usa el ítem del Schedule Trigger).
- Salida: `{ "referencia_us": "<cadena decimal>" }`, donde la cadena es la representación decimal del entero `Date.now() * 1000` (microsegundos), calculado con `BigInt` para no depender de la precisión de coma flotante. Por ejemplo, con `Date.now()` igual a `1797638400123`, `referencia_us` es `"1797638400123000"`. Es la captura del reloj: el único fragmento que lo lee, y lo lee exactamente una vez por llamada.

*Fragmento `validacion`: `validar(entrada)`.*
- Entrada: `{ "referencia_us": <instante>, "consulta": <llamada del GET> }`.
- Salida:

```json
{
  "accion": "continuar | detener",
  "recibidos": 0,
  "omitidos": 0,
  "para_calcular": [],
  "registros": []
}
```

- Con `accion` igual a `detener`, la consulta falló o la lista incumple el contrato: `para_calcular` es vacía, `omitidos` es 0, `registros` contiene un único registro (el de la condición de parada) y `recibidos` es la longitud de la lista si la consulta devolvió un 200 cuyo cuerpo es una lista JSON de objetos, y 0 en otro caso.
- Con `accion` igual a `continuar`, `recibidos` es la longitud de la lista (la consulta devolvió un 200 cuyo cuerpo es una lista JSON de objetos); `para_calcular` contiene un Shipment válido (estructura siguiente) por cada elemento que cumple las cuatro condiciones de «Datos válidos para el cálculo de WF2», en el orden de la lista; `registros` contiene un registro de omisión por cada elemento que no las cumple, en el orden de la lista; y `recibidos` es igual a `omitidos` más la longitud de `para_calcular`.
- **Orden de las comprobaciones de contrato.** Se comprueban en este orden y la validación termina en la primera que falla, con un único registro: (1) el resultado de la consulta, según la tabla de categorías; (2) el cuerpo es una lista; (3) cada elemento, en el orden de la lista, es un objeto JSON (ni lista ni `null`); (4) cada elemento, en el orden de la lista, tiene un `id` presente y válido («Errores de FastAPI en WF2»); (5) no hay `id` duplicados, y el registro lleva el `shipment_id` del primer elemento, en el orden de la lista, cuyo `id` repite el de uno anterior; (6) cada elemento, en el orden de la lista, tiene presentes las propiedades exigidas `assigned_at`, `estimated_delivery` y `priority`, comprobadas en ese orden. Las condiciones de los datos solo se evalúan si pasan las seis.

Shipment válido (cada elemento de `para_calcular`):

```json
{
  "shipment_id": "<id exactamente como lo devolvió la API>",
  "asignado_us": "<instante de assigned_at>",
  "estimado_us": "<instante de estimated_delivery>",
  "priority": "normal | high | critical",
  "referencia_us": "<instante de referencia recibido>"
}
```

*Fragmento `calculo`: `calcular(entrada)`.*
- Entrada: un Shipment válido.
- Salida:

```json
{
  "shipment_id": "<el mismo>",
  "delay_risk_score": 0.7,
  "delay_risk_score_texto": "0.700000000000000"
}
```

`delay_risk_score` es el número JSON que se obtiene del decimal normalizado a partir de su texto («Cálculo exacto», sección 6) y es el único valor que se envía en el body del `PATCH`, `{ "delay_risk_score": <número> }` (sección 7). `delay_risk_score_texto` es ese decimal con su parte entera, un punto y quince decimales (`"1.000000000000000"` en el tope); sirve para registrar y comprobar el valor normalizado sin pasar por coma flotante.

*Fragmento `clasificacion`: `clasificar(entrada)` y `resumir(entrada)`.*
- `clasificar`, entrada: `{ "shipment_id": <texto>, "delay_risk_score_enviado": <número>, "llamada": <llamada del PATCH> }`, donde `shipment_id` es el de la ruta del `PATCH` y el número es el del body. Salida:

```json
{
  "accion": "continuar | detener",
  "actualizado": false,
  "registro": {}
}
```

`registro` es un registro con `etapa` igual a `actualizacion`. `actualizado` es `true` solo cuando la categoría es `riesgo_actualizado`.
- `resumir`, función auxiliar del fragmento `clasificacion`. Entrada: `{ "recibidos": <entero>, "omitidos": <entero>, "resultados": [ <salida de clasificar>, ... ] }`, con `recibidos` y `omitidos` de la salida de `validar` y un elemento de `resultados` por cada invocación del nodo HTTP Request del `PATCH`, en orden. Solo se invoca con los resultados de una pasada que terminó sin detenerse: todos tienen `accion` igual a `continuar` (un 200 que cumple el contrato, un 400 o un 404). Su comportamiento ante un resultado con `accion` igual a `detener` queda fuera de este contrato, y ninguna prueba lo presenta como una pasada real. Salida: un `resumen` (estructura anterior) con los contadores de «Resumen de la pasada». `resumir` la ejecuta el nodo Code «resumen» (que contiene el fragmento `clasificacion`), una vez, al terminar una pasada sin detenerse, con los resultados que reúne el flujo («Estado acumulado de la pasada» en «Fase F3a de WF2: contrato de integración con n8n»). Esa integración es el contrato objetivo de F3a: su verificación en n8n, incluida la forma en que Loop Over Items entrega los resultados acumulados, queda pendiente («Verificación pendiente de WF2 en n8n»). Esta subsección no afirma que el nodo «clasificación» pueda recibir los resultados acumulados del bucle.

### Gramática de fechas de WF2

WF2 interpreta `assigned_at` y `estimated_delivery` con una gramática propia, estricta, que no depende de ninguna función de análisis de fechas de la plataforma: en particular, no usa `new Date(texto)` para interpretar un texto sin designador de zona. Acepta únicamente:

```
timestamp = fecha %x54 hora [ "." 1*6DIGIT ] [ zona ]
fecha     = 4DIGIT "-" 2DIGIT "-" 2DIGIT
hora      = 2DIGIT ":" 2DIGIT ":" 2DIGIT
zona      = %x5A / ( ( "+" / "-" ) 2DIGIT ":" 2DIGIT )
```

La notación es ABNF (RFC 5234). `%x54` es la `T` mayúscula y `%x5A` la `Z` mayúscula (en ABNF solo los códigos hexadecimales distinguen mayúsculas de minúsculas). `DIGIT` son únicamente los dígitos ASCII `0` a `9`. `fecha` es `AAAA-MM-DD` y `hora` es `hh:mm:ss`. La fracción, `1*6DIGIT`, tiene de uno a seis dígitos. La zona es la `Z` o un offset numérico con signo.

- **Con `Z`:** instante UTC.
- **Con offset numérico `±hh:mm`:** se convierte al instante UTC equivalente.
- **Sin designador de zona** (timestamp heredado): se interpreta expresamente como UTC (sección 6).

Reglas de análisis:
- La fracción de segundo es opcional y se interpreta como microsegundos exactos (se completa con ceros a la derecha hasta seis dígitos): `.1` y `.100000` son el mismo instante.
- El offset, si existe, es `±hh:mm` con dos puntos, `hh` entre 00 y 23 y `mm` entre 00 y 59.
- Se validan una fecha y una hora que existan realmente: año 0001–9999 (el rango de `datetime` de Python, de donde proceden las fechas de la API), mes 01–12, día válido para ese mes y año (años bisiestos incluidos), hora 00–23, minuto 00–59 y segundo 00–59.
- **Rango del instante UTC.** El instante resultante, ya convertido a UTC, está entre `0001-01-01T00:00:00Z` y `9999-12-31T23:59:59.999999Z`, ambos incluidos. Una fecha cuyo offset produce un instante UTC fuera de ese rango es inválida: por ejemplo, `0001-01-01T00:00:00+01:00` equivale a `0000-12-31T23:00:00Z` y `9999-12-31T23:59:59-01:00` equivale a `10000-01-01T00:59:59Z`. Validar el año 0001–9999 de la fecha escrita no basta: el rango se comprueba también después de la conversión.
- Se rechazan, y la fecha es inválida («Datos válidos para el cálculo de WF2»): un valor que no es un texto; una fecha sin hora; el separador de espacio; `t` o `z` en minúscula; una fracción de más de seis dígitos; un offset sin dos puntos o con horas o minutos fuera de rango; el segundo 60; la hora 24; un instante UTC fuera del rango anterior; espacios al principio o al final; un texto vacío; y cualquier formato no incluido arriba.

Esta es la única gramática que WF2 acepta: es más estricta que la regla general de la sección 6 («Lectura»), que solo fija que un texto sin designador se interpreta como UTC y no como hora local.

### Datos válidos para el cálculo de WF2

WF2 solo calcula el riesgo de un Shipment cuando se cumplen todas estas condiciones:

1. `assigned_at` y `estimated_delivery` tienen valor (no son nulos) y pueden interpretarse como fecha y hora UTC (sección 6, «Convención temporal de las columnas `timestamp`») con la gramática de «Gramática de fechas de WF2».
2. `estimated_delivery` es posterior a `assigned_at`.
3. `assigned_at` no es posterior al instante de referencia de la pasada (párrafo «Reloj», más abajo).
4. `priority` es exactamente uno de los textos `normal`, `high` o `critical` (sección 6). La comparación es exacta y sensible a mayúsculas y minúsculas: no se aplica `trim` ni ninguna otra normalización, de modo que `Critical`, `HIGH`, ` high` y `normal ` son inválidos, igual que `urgent`, un texto vacío y un valor que no es un texto (número, booleano, objeto o lista).

Ante un Shipment que incumple alguna condición, WF2 registra el resultado en su ejecución de n8n (el id del Shipment y la condición incumplida: registro operativo, no una notificación externa ni una auditoría persistente), no envía `PATCH /api/shipments/{id}/risk` para ese Shipment y continúa con los demás. No estima ni sustituye ninguna fecha ni prioridad, y no modifica el `delay_risk_score` que ese Shipment ya tenga almacenado.

**Orden de evaluación y condición registrada.** Las condiciones se evalúan en el orden 1, 2, 3, 4, y cada una solo si se cumplieron las anteriores. Si un Shipment incumple varias, WF2 registra únicamente la primera incumplida según ese orden: las siguientes no se evalúan ni se registran, de modo que el resultado es determinista y cada Shipment omitido produce un solo registro. La condición 1 comprueba primero `assigned_at` y después `estimated_delivery`; si ninguna de las dos fechas es válida, se registra `assigned_at`. El `motivo` del registro es exactamente uno de estos identificadores (categoría `omitido_por_datos`, acción `omitir`; «Contrato de datos de los fragmentos de WF2»):

| `motivo` | Condición incumplida |
|---|---|
| `assigned_at_no_interpretable` | 1: `assigned_at` es nulo o no cumple la gramática de fechas |
| `estimated_delivery_no_interpretable` | 1: `assigned_at` es válido y `estimated_delivery` es nulo o no cumple la gramática de fechas |
| `estimated_delivery_no_posterior` | 2 |
| `assigned_at_posterior_a_la_referencia` | 3 |
| `priority_invalida` | 4: `priority` es nula o no es exactamente `normal`, `high` o `critical` |

**Reloj.** Al comienzo de cada ejecución, WF2 captura un único instante UTC (el instante de referencia) y lo usa en todos los cálculos de esa pasada: el tiempo transcurrido de la fórmula (sección 6) y la condición 3. La captura la hace un nodo Code al principio de la ejecución, antes de la consulta, con `Date.now()` y una sola vez; el valor en milisegundos se convierte a microsegundos (`milisegundos × 1000`) y se inyecta como parámetro en la lógica pura («Arquitectura de WF2 en n8n»). No vuelve a leer el reloj durante la pasada. Un `assigned_at` igual al instante de referencia es válido; uno posterior no lo es. En el MVP no se aplica ninguna tolerancia de reloj. Como la referencia se captura antes de la consulta, un Shipment asignado entre la captura y la respuesta de la consulta tiene un `assigned_at` posterior a la referencia: incumple la condición 3, se registra y se omite en esa pasada, y la siguiente ejecución lo procesa; no es una anomalía de datos.

**Precisión.** WF2 conserva los microsegundos exactos de las fechas de entrada y de sus diferencias y no los trunca a milisegundos (a diferencia de la presentación de React, sección 6). Las comparaciones de las condiciones 2 y 3 y el cálculo de la fórmula se hacen en microsegundos enteros.

### Errores de FastAPI en WF2

WF2 registra cada resultado de esta subsección en su ejecución de n8n (registro operativo; incluye el id del Shipment y el código HTTP cuando existen). «Detener» significa terminar la ejecución sin procesar más Shipments y que la ejecución termina como fallida en n8n («Registro y estado de la ejecución»); la siguiente ejecución del Cron (cada 15 minutos) vuelve a calcular desde la consulta. WF2 no reintenta ninguna llamada dentro de una misma pasada.

**Consulta (`GET /api/shipments?status=in_transit`).** WF2 valida la lista completa (cuerpo, `id` y propiedades exigidas de todos los elementos) antes de enviar el primer `PATCH`, de modo que un error de contrato no deja una pasada a medias. Las propiedades exigidas son `assigned_at`, `estimated_delivery` y `priority` (sección 7, «`GET /api/shipments` — respuesta»). Un UUID válido es el texto canónico `8-4-4-4-12` de dígitos hexadecimales, en mayúsculas o minúsculas (sección 10.1); la comparación de UUID no distingue mayúsculas de minúsculas.

| Resultado | Acción |
|---|---|
| Respuesta distinta de 200 (incluidos 401, 403, 503 y 5xx), timeout, error de comunicación o fallo no reconocido («Adaptadores a n8n») | Registra y detiene. |
| 200 cuyo cuerpo no es una lista JSON de objetos | Error de contrato: registra y detiene. |
| Un elemento sin `id` o con un `id` que no es un UUID válido | Error de contrato: registra y detiene. |
| Dos o más elementos con el mismo `id` (la comparación no distingue mayúsculas de minúsculas) | Error de contrato global: registra y detiene antes de enviar el primer `PATCH`. |
| Un elemento al que le falta una propiedad exigida (la clave no está en el objeto) | Error de contrato: registra y detiene. |
| `assigned_at` o `estimated_delivery` presente pero nulo o inválido | Registra el Shipment y la condición incumplida, omite el Shipment y continúa («Datos válidos para el cálculo de WF2»). |
| `priority` presente pero nula o inválida | Registra la anomalía, omite el Shipment y continúa. |

**Lista vacía.** Un 200 con una lista vacía es válido: la ejecución termina correctamente, sin enviar ningún `PATCH`, y registra el resumen de la pasada con los cuatro contadores en cero («Registro y estado de la ejecución»).

**Actualización individual (`PATCH /api/shipments/{id}/risk`).**

| Resultado | Acción |
|---|---|
| 200 que cumple el «Contrato de la respuesta 200 del `PATCH`» (más abajo) | Éxito: registra el riesgo actualizado y continúa. |
| 200 que incumple ese contrato (sin objeto JSON, con un `id` distinto del solicitado o con un `delay_risk_score` ausente, no numérico, nulo, no finito, fuera de 0–1 o que difiere del enviado en más de 1e-9) | Error de contrato: registra y detiene. |
| 400 (documentado: el Shipment ya no está en `in_transit`) | Registra y continúa; no es una anomalía de datos. |
| 404 (Shipment inexistente) | Registra y continúa. |
| 422 (body inválido o `delay_risk_score` fuera de 0–1) | Error de contrato: registra y detiene. |
| 401, 403 o 503 | Registra y detiene. |
| Timeout, error de comunicación o respuesta 5xx distinta de 503 | Registra un resultado incierto y detiene; no se reintenta en esa pasada. WF2 no asume que el score quedó persistido ni que no. |
| Cualquier otro código o un fallo no reconocido («Adaptadores a n8n») | Registra un resultado inesperado y detiene. |

**Contrato de la respuesta 200 del `PATCH`.** Una respuesta 200 es un éxito solo si cumple todo lo siguiente; si incumple cualquier punto, es un error de contrato:
- el cuerpo es un objeto JSON;
- su `id` es el del Shipment solicitado (la comparación de UUID no distingue mayúsculas de minúsculas);
- `delay_risk_score` es una propiedad obligatoria del objeto: su ausencia es un error de contrato;
- su valor es un número JSON: se rechazan los textos (incluso los numéricos, como `"0.8"`), los booleanos, `null`, los objetos y las listas;
- ese número es finito y está entre 0 y 1, ambos incluidos;
- difiere del valor enviado en una diferencia absoluta menor o igual que 1e-9.

**Configuración de las llamadas HTTP.** Los dos nodos HTTP Request (`GET` y `PATCH`):
- usan un timeout de 30.000 ms y no reintentan (`Retry On Fail` desactivado). Es la configuración inicial del MVP, no un SLA, y se escribe en el README;
- reciben el código HTTP y el cuerpo de la respuesta y no fallan por un código distinto de 2xx (`Never Error`), de modo que la clasificación decide con el código recibido;
- no siguen redirecciones, para que un 3xx se clasifique como código inesperado. La opción se desactiva expresamente en los dos nodos: según el código fuente leído, si se omite, el nodo 4.x las sigue (L-7);
- tienen `On Error: Continue`, con una única salida principal, y `Always Output Data` desactivado (F3a-P2, que sustituye a `Continue (using error output)` de F2a). En la matriz M-02, con `Continue` (C y D), los 16 escenarios ejecutables de cada configuración se observaron por la única salida principal del HTTP Request; el escenario de credencial ausente quedó bloqueado (README de `automation/`). El adaptador separa los fallos de las respuestas por su estructura. No se ocultan excepciones ni se convierte ningún fallo en éxito;
- reciben el cuerpo de forma que una respuesta que no es JSON pueda clasificarse como error de contrato en lugar de abortar el nodo;
- usan `Response Format: Text` y entregan la respuesta completa (`Include Response Headers and Status`), de modo que el adaptador de «Adaptadores a n8n» interprete el cuerpo, que no siempre llega como texto, y obtenga el código, y no tienen activado `Execute Once` (detalle en «Salidas y formato de respuesta de los nodos HTTP Request»);
- conectan esa salida al adaptador de su nodo Code, que clasifica cada ítem por su estructura.

**Timeout y límites de FastAPI y PostgreSQL.** Evidencia del backend: los límites de PostgreSQL de la sección 6 (`lock_timeout`, `statement_timeout` e `idle_in_transaction_session_timeout`) los elige el operador, no tienen valor por defecto y la aplicación los fija solo en la transacción de la asignación y de la creación de pedido. `PATCH /api/shipments/{id}/risk` bloquea la fila del Shipment (sección 6, «Orden de bloqueos») y el spec no le define un límite de espera propio. Consecuencias: (1) no hay incompatibilidad con este contrato, porque un timeout es un resultado incierto ya tratado en la tabla anterior (n8n detiene la pasada y FastAPI puede confirmar el score después, sección 6, «Límites de espera y de duración», viñeta «Alcance de la cota»); (2) ningún timeout de n8n garantiza una respuesta; (3) con contención sobre la fila de un Shipment, la espera podría superar los 30.000 ms. **Pendiente de decisión** (fuera de este contrato documental, requiere documentarlo antes en las secciones 6 y 7): fijar para `PATCH /api/shipments/{id}/risk` un límite de espera de bloqueo propio, menor que el timeout de n8n.

**Registro y estado de la ejecución.** Cada resultado de WF2 produce un registro estructurado en los datos de la ejecución de n8n, con estos campos: etapa, `shipment_id` (cuando exista), categoría, código HTTP (cuando exista), motivo y acción adoptada (continuar, omitir o detener). Los valores admitidos de `categoria` son siete: riesgo actualizado, Shipment omitido por datos, estado cambiado, Shipment inexistente, error de contrato, resultado incierto y resultado inesperado; sus identificadores y los de las demás propiedades del registro están en «Contrato de datos de los fragmentos de WF2». La categoría «configuración o autorización» (`configuracion_o_autorizacion`) está reservada: WF2 no la emite y no es un valor admitido de `categoria`. No se registra ningún secreto ni cabecera sensible; en particular, nunca `X-N8N-API-Key`. Una pasada que termina sin detenerse es una ejecución correcta y registra el resumen de la pasada («Resumen de la pasada», más abajo), una estructura independiente de los registros. Una condición que obliga a detener la pasada produce una ejecución fallida en n8n (Stop And Error o un mecanismo equivalente), con el diagnóstico disponible en los datos de la ejecución. Las omisiones de Shipment («Datos válidos para el cálculo de WF2») y los resultados 400 y 404 del `PATCH`, que permiten continuar, no hacen fallar por sí solos la ejecución. La instancia conserva las ejecuciones correctas y las fallidas («Registro de ejecuciones de n8n y conservación»). Es un registro operativo, no una auditoría persistente.

**Resumen de la pasada.** Una pasada que termina sin detenerse produce un único `resumen`, una estructura independiente de los registros («Contrato de datos de los fragmentos de WF2»), con cuatro contadores, todos enteros no negativos:
- `recibidos`: número de elementos de una respuesta 200 de la consulta cuyo cuerpo es una lista JSON de objetos (0 con una lista vacía). Si la consulta falla, responde con un código distinto de 200 o devuelve un cuerpo que no es una lista de objetos, es 0.
- `omitidos`: número de esos elementos que incumplieron alguna condición de «Datos válidos para el cálculo de WF2» y por eso no recibieron ningún `PATCH`.
- `patch_intentados`: número de veces que WF2 invoca el nodo HTTP Request del `PATCH /api/shipments/{id}/risk`, una por cada Shipment válido. Se cuenta desde la invocación del nodo, con independencia de su resultado. Contarlo no afirma que FastAPI recibiera la petición: ante un error de comunicación, WF2 no puede saberlo.
- `actualizados`: número de `PATCH` intentados cuya respuesta fue un 200 que cumple el «Contrato de la respuesta 200 del `PATCH`». Es la única confirmación de actualización que WF2 cuenta; un 400 o un 404 no lo es.

Un `PATCH` intentado no es, por tanto, una actualización confirmada: `patch_intentados` menos `actualizados` cuenta los intentos que no terminaron en esa confirmación. En una pasada que termina sin detenerse se cumplen siempre dos igualdades: `recibidos` es igual a `omitidos` más `patch_intentados` (cada elemento recibido se omite o recibe un `PATCH`), y `patch_intentados` menos `actualizados` es igual al número de resultados 400 y 404 registrados en la pasada (los únicos resultados de un `PATCH` que permiten continuar sin ser una actualización). Un resultado que detiene la pasada (un 200 que incumple el contrato, un timeout, un error de comunicación o cualquier otro de los que detienen) no produce `resumen`: una pasada detenida no tiene resumen y su diagnóstico es el registro de la condición de parada y los registros ya emitidos en la ejecución.

**Alertas repetidas (comportamiento conocido del MVP).** Tras confirmar (commit) un `PATCH` con `delay_risk_score > 0.7`, FastAPI intenta publicar un evento `risk_alert` (sección 8); la publicación es best-effort, de modo que ese intento puede no llegar a publicar el evento. Cuando la publicación tiene éxito, ejecuciones sucesivas pueden repetir el `risk_alert` de un mismo Shipment, porque WF2 envía un `PATCH` por cada Shipment válido en cada pasada. Es un comportamiento conocido del MVP. La deduplicación no forma parte del MVP y queda como mejora posterior; este documento no define ninguna.

**Comprobación pendiente.** Auditar el consumidor React para verificar que los `risk_alert` repetidos no se conviertan en notificaciones acumulativas incorrectas.

### Concurrencia de ejecuciones de WF2

- WF2 no envía `PATCH` en paralelo: dentro de una pasada procesa los Shipments de uno en uno.
- n8n no serializa por sí solo las ejecuciones de un workflow y este documento no lo asume. Si una pasada dura más que el intervalo del Cron, o si se lanza una ejecución manual, pueden coincidir dos ejecuciones de WF2: cada una usa su propio instante de referencia y puede enviar un `PATCH` al mismo Shipment.
- **Decisión: WF2 no está listo para producción, ni para una instancia compartida, hasta que se garantice la exclusión entre ejecuciones**, es decir, que dos ejecuciones de WF2 no se solapen. Mientras esa garantía no exista, WF2 no se activa en la instancia real ni en una compartida y su Definition of Done no se da por cumplida para ese entorno (sección 14). El solapamiento no se acepta como comportamiento conocido del MVP, y este documento no define ninguna deduplicación de `PATCH` ni asume que n8n serializa.
- **Mecanismo de integración (instancia desechable y dedicada).** `N8N_CONCURRENCY_PRODUCTION_LIMIT=1` serializa las ejecuciones programadas, y las ejecuciones manuales se lanzan de una en una y sin coincidir con una programada. Es un mecanismo de prueba y **no** es la solución para la instancia compartida o producción: el límite es global a la instancia, afecta a todos los workflows que se ejecutan en ella, y no cubre las ejecuciones manuales.
- **Solución para la instancia compartida o producción: pendiente de decisión y bloqueante.** Debe garantizar la exclusión entre las ejecuciones de WF2, programadas y manuales, sin depender de un límite que afecte a otros workflows. Se decide y se documenta en este documento antes de activar WF2 en esa instancia, y se prueba con dos ejecuciones solapadas (sección 14). Este documento todavía no elige ninguna solución.

### Verificación pendiente de WF2 en n8n

Lo descrito para los nodos de WF2 es el contrato objetivo, no un hecho comprobado. Antes de dar WF2 por cumplido se verifica en la versión de n8n que se fije («Exportaciones de workflows y configuración inicial de n8n») y su resultado se registra en el README de `automation/`:
- un nodo Code admite `BigInt` y `Date.now()`, y los enteros en cadena viajan entre nodos;
- un HTTP Request con `Never Error` y respuesta completa entrega el código y el cuerpo de una respuesta no 2xx; por qué salida entrega, con la configuración de «Configuración de las llamadas HTTP», un timeout, un error de comunicación y un error previo al envío; y cómo se comporta con un cuerpo vacío o que no es JSON;
- qué limita exactamente la opción de timeout (las cabeceras de la respuesta o la duración total), que no se siguen redirecciones y que `Retry On Fail` está desactivado;
- Loop Over Items procesa de uno en uno y en orden, y Stop And Error produce una ejecución fallida con el diagnóstico en los datos de la ejecución;
- la zona local efectiva del proceso Node.js de n8n con `GENERIC_TIMEZONE=America/New_York` y la zona del workflow (con `TZ=America/New_York` si hace falta);
- `N8N_CONCURRENCY_PRODUCTION_LIMIT=1` serializa las ejecuciones programadas y no cubre las manuales;
- los números `0` y `1` que serializa JavaScript sin parte decimal son aceptados por FastAPI como `float` en `delay_risk_score`;
- la forma de los datos de «Contrato de datos de los fragmentos de WF2», que no se da por comprobada: cómo se obtiene la `llamada` de cada nodo HTTP Request (código y cuerpo con `Never Error`; forma y salida de un timeout y de un error de comunicación) y cómo se interpreta un cuerpo que no es JSON;
- cómo un nodo Code recibe sus datos y devuelve los suyos: el modo de ejecución del nodo (una vez para todos los ítems o una vez por ítem), la lectura de la salida de un nodo anterior por su nombre y el emparejamiento de ítems dentro del bucle (el `shipment_id` y el `delay_risk_score` enviados deben llegar a «clasificación» junto con la respuesta del `PATCH`);
- que los enteros en cadena de hasta 18 dígitos, incluidos los negativos, viajan entre nodos sin pérdida;
- cómo la lista `para_calcular` se convierte en un ítem por Shipment para Loop Over Items y qué ocurre con cero ítems (lista vacía o todos omitidos): si los nodos posteriores se ejecutan y, por tanto, si el resumen de una pasada sin `PATCH` llega a registrarse;
- cómo la acción `detener` conduce a Stop And Error y qué parte del registro queda en los datos de la ejecución fallida;
- la ejecución efectiva de `resumir`: F3a la sitúa en el nodo «resumen» y define su integración con el bucle («Fase F3a de WF2: contrato de integración con n8n»); que ese diseño funcione en n8n, y que reciba los resultados acumulados de Loop Over Items, se verifica en F3b;
- que ninguna ejecución termina como correcta sin un único resumen válido (R-END), con el mecanismo que se decida (F3a-P3);
- el código de adaptación que lee la entrada de un nodo Code y devuelve ítems de n8n, que no forma parte de la fase F2b;
- que la versión de Node.js que ejecuta los nodos Code de n8n admite lo que usan los fragmentos: la versión con la que se ejecutan las pruebas aisladas no es una prueba de ello;
- la exportación no contiene el valor de ninguna credencial.

Los puntos anteriores concretan su contrato en «Fase F3a de WF2: contrato de integración con n8n» y su verificación es el alcance de «Fase F3b de WF2: implementación del workflow y validación real en n8n».

### Fase F2b de WF2: lógica canónica aislada

F2b implementa la lógica canónica de WF2 fuera de n8n. Sigue al cierre documental del contrato (F2a) y su alcance es exclusivamente este:

1. `automation/wf2/wf2-logic.js`, con los cuatro fragmentos `referencia`, `validacion`, `calculo` y `clasificacion`, tal como los define «Contrato de datos de los fragmentos de WF2».
2. Las pruebas de lógica aislada de la sección 14, ejecutadas fuera de n8n y de FastAPI y sobre el texto de los fragmentos extraído de `wf2-logic.js`, no sobre una copia.
3. Un oráculo independiente de la lógica bajo prueba, un reloj fijo, la validación completa de la lista y de cada Shipment, la gramática de fechas, los microsegundos exactos, el cálculo entero con su redondeo y la clasificación de las respuestas del `GET` y del `PATCH`.
4. La matriz de zonas horarias del proceso: `UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo` (sección 14).
5. El registro de los resultados reales de esas pruebas en el README de `automation/`, sin afirmar que la integración con n8n esté verificada.

**Fuera de F2b.**
- La exportación JSON final de WF2 y cualquier workflow, incluido uno ficticio o parcial presentado como WF2.
- La importación o la activación del workflow en cualquier instancia de n8n.
- Las pruebas de código real extraído de una exportación (sección 14, «Código real de los nodos»).
- La integración con FastAPI y PostgreSQL (nivel de integración de la sección 14).
- La verificación operativa en n8n de los nodos HTTP Request, Loop Over Items y Stop And Error y del resto de «Verificación pendiente de WF2 en n8n», incluido el código de adaptación a n8n.
- La garantía de exclusión entre ejecuciones de WF2 («Concurrencia de ejecuciones de WF2»).

Todo lo anterior sigue pendiente y es obligatorio para declarar WF2 completo: cerrar F2b no cumple por sí sola la Definition of Done de WF2.

**Restricciones.** F2b no modifica FastAPI, PostgreSQL ni ningún contrato de API (secciones 6 y 7), no introduce escrituras a la base de datos desde n8n (sección 4) y no cambia otros apartados de este documento. No añade dependencias: las pruebas usan el ejecutor de pruebas integrado de Node.js, y una dependencia nueva se justifica antes de añadirla.

**Registro de resultados.** Tras ejecutar las pruebas, el README de `automation/` registra el resultado real, no el esperado: la versión de Node.js, el comando, cada zona del proceso, el número de pruebas ejecutadas, superadas y falladas, y la fecha. Declara que son pruebas de lógica aislada que no se ejecutaron en n8n, que la versión de Node.js del entorno de pruebas no se da por equivalente a la de n8n y que el resto del alcance excluido sigue pendiente. No registra como cumplida ninguna prueba que no se haya ejecutado.

**Criterio de cierre.** F2b se da por cerrada cuando existen los cuatro fragmentos, las pruebas de lógica aislada de la sección 14 (todas salvo «Código real de los nodos») se han ejecutado en las cuatro zonas y su resultado real está registrado en el README.

### Fase F3a de WF2: contrato de integración con n8n

F3a es una fase exclusivamente documental. Sigue al cierre de F2b y define cómo se integran con n8n los cuatro fragmentos canónicos de «Contrato de datos de los fragmentos de WF2»: el flujo de nodos, los adaptadores que traducen lo que entrega n8n a las entradas de esas funciones, los errores propios de n8n, el estado de una pasada, la composición del código de los nodos, los criterios de aceptación y la Definition of Done. No cambia la lógica canónica de F2b ni ninguna de sus decisiones («Fase F2b de WF2: lógica canónica aislada»), ni FastAPI, PostgreSQL ni ningún contrato de API. **F3a no afirma que el workflow completo de WF2 exista.** De las pruebas de F3b, M-01 quedó completada y superada el 2026-12-29 mediante la captura de identidad e inventario temporal de nodos. M-02 cuenta con una matriz comparativa A-D de 17 escenarios por configuración: se ejecutaron 16 escenarios en cada configuración, para un total de 64 ejecuciones del HTTP Request; el escenario de credencial ausente quedó bloqueado en las cuatro. La sonda incluyó un nodo Code conectado a las salidas del HTTP Request, que recibió y devolvió los ítems sin transformarlos. Se observaron 65 invocaciones del Code: 16 en A, 17 en B, 16 en C y 16 en D. La diferencia corresponde a B-17, en el que las dos salidas activas produjeron dos ejecuciones independientes del Code. La exportación JSON de la sonda correspondiente a D se conserva en `automation/wf2/test-support/exports/M-02-sonda-http-request-D.json`, con SHA-256 `9e1b5769767a492bb80b5c5e7f177636dc13276af5132409a640034f60ad1aac`. Confirma su estructura, conexión principal al Code, configuración y estado inactivo. M-02 sigue incompleta: no se pudo probar el comportamiento sin credencial, no se registraron sistemáticamente los estados finales de cada ejecución y no se han versionado los datos de ejecución saneados. El Code de sondeo verifica la transmisión, no los adaptadores de WF2. Por tanto, M-02 no se declara superada. El resto de esta subsección describe el contrato objetivo y se verifica en F3b («Fase F3b de WF2: implementación del workflow y validación real en n8n»).

**Evidencia disponible y su límite.** El autor informó pruebas en una instancia aislada de n8n 2.34.4, con el nodo HTTP Request en su versión 4.5: un `GET` y un `PATCH` reales de FastAPI con `X-N8N-API-Key`, con la persistencia del `PATCH` confirmada por un `GET` posterior; la validación y el cálculo con los fragmentos canónicos; la clasificación de respuestas reales 200, 400, 401, 403, 404 y 422; la clasificación de respuestas 500 y 503 simuladas con servidores auxiliares (no las generó el `PATCH` real de FastAPI); la captura de `ECONNREFUSED` y de `ECONNABORTED` por un timeout real de 1.000 ms, ambos con servidores auxiliares; y, con `On Error: Continue (using error output)`, objetos de error que llegaron por la salida principal y no pudieron consumirse por la salida de error. Estos experimentos históricos no están versionados con sus exportaciones ni datos de ejecución saneados, no se generalizan a otras versiones ni configuraciones y no sustituyen las pruebas de «Integración con n8n (fase F3b)» (sección 14). El README de `automation/` conserva su registro y distingue estos experimentos de la matriz M-02, cuya evidencia y limitaciones se detallan por separado. La instancia fija n8n 2.34.4 y su actualización no está autorizada.

**Estado de implementación.**

| Elemento | Estado |
|---|---|
| Prototipo parcial de dos nodos («Prototipo parcial de WF2») | Documentado a partir de una comprobación anterior de la instancia; su existencia actual no se ha verificado. No es WF2 |
| Experimentos en la instancia aislada, incluida una adaptación experimental de errores | Informados por el autor y no versionados. No son el workflow completo ni los adaptadores de este contrato |
| Workflow completo conforme a F3a | No hay evidencia de que exista; el repositorio no contiene ninguno |
| Adaptadores de este contrato | No implementados |
| Exportación final versionada | No existe |
| Pruebas `M-01` a `M-24` y `P-01` a `P-04` | `M-01` completada y superada el 2026-12-29; `M-02` con 64 ejecuciones HTTP, 65 invocaciones de Code y 4 escenarios bloqueados, todavía incompleta (README de `automation/`); ninguna otra ejecutada |

**Lectura estática del código de n8n.** Se leyó el código público de `n8n-io/n8n` en la etiqueta `n8n@2.34.4` (commit `a2526d8e9e0c6c081f48f092152db3e5c938fe06`): el motor de ejecución (`workflow-execute.ts`), los nodos HTTP Request 4.5 (con `toText` y `createErrorDetails`), Loop Over Items 3 y Schedule Trigger, el cliente HTTP y el acceso a otros nodos. 2.34.4 es la versión capturada en la instancia aislada (CLI dentro del contenedor, README de `automation/`). M-01 quedó completada y superada el 2026-12-29 mediante una exportación temporal de inventario: se registraron los `typeVersion` de los nodos inventariados y las propiedades de esa exportación. La exportación final de WF2 se verificará por separado mediante M-23. Si la versión de la instancia cambia, la lectura debe repetirse. **No es una ejecución** ni demuestra que la imagen en uso contenga ese código: orienta el contrato y las sondas, y cada punto se confirma en F3b. Los puntos sobre el HTTP Request suponen respuesta completa, `Response Format: Text` y ninguna paginación.

| Id | Lo que muestra el código | Consecuencia para el contrato |
|---|---|---|
| L-1 | El HTTP Request emite un ítem por cada ítem de entrada (respuesta o error), o falla | El código no muestra un camino por el que el `GET` o el `PATCH` queden sin ítems |
| L-2 | Un error de una petición ya creada (red, timeout, o una URL que el nodo admite y el cliente rechaza) se emite como `{ error, details }`. `details` es `{ message, description?, httpCode, body, context }`, o `null` si no puede construirse. Sin respuesta HTTP, `httpCode` puede ser el código del error (`ECONNREFUSED`, `ECONNABORTED`) y `body` es `null`, no una propiedad ausente. El motor solo traslada a la salida de error los ítems cuyo `json` es `{ error }` o `{ error, message }` (o que llevan `error` fuera de `json`) | Con `Continue (using error output)` estos ítems salen por la salida principal, como se observó. `details.httpCode` no es un código HTTP |
| L-3 | Lo que el nodo lanza antes de crear la petición (por ejemplo, una credencial que no puede leerse, o una URL que no es texto, está vacía o no empieza por `http://` o `https://`) se emite como `{ error }`, con `error` de texto y sin `details` | Con `Continue (using error output)` salen por la salida de error |
| L-4 | `Always Output Data` añade un ítem vacío a la salida principal cuando esa salida queda vacía, sin mirar la de error. Un nodo de una sola entrada que recibe ítems de dos salidas se ejecuta una vez por cada una | Combinado con la salida de error, un error que salga por ella (L-3) ejecutaría dos veces el adaptador |
| L-5 | El cliente HTTP interpreta un cuerpo JSON antes del modo `Text`. `toText` vuelve a serializar solo objetos y arrays no nulos: un número, un booleano, `null` o una cadena pasan como valor primitivo, y un cuerpo vacío queda `undefined` | La propiedad de cuerpo puede ser texto, número, booleano o `null`, o faltar; el texto no es necesariamente el recibido |
| L-6 | Una lista se divide en un ítem por elemento solo sin respuesta completa. Con formato `JSON`, un cuerpo no vacío que no es JSON se convierte en un error y se pierde el código | Fundamento de «Salidas y formato de respuesta de los nodos HTTP Request» |
| L-7 | Si la opción de redirecciones no está configurada, el nodo 4.x las sigue | Se desactiva expresamente |
| L-8 | Loop Over Items entrega por `done` los ítems devueltos al bucle, en orden. Si una iteración no le devuelve ningún ítem, no vuelve a ejecutarse | No hay `done` y la ejecución puede terminar como correcta sin «resumen» |
| L-9 | Si un nodo que continúa ante errores lanza una excepción, el motor pasa sus ítems de entrada por la salida principal | El adaptador recibe algo que no reconoce |
| L-10 | Con `executionOrder: v1`, las ramas que salen de un nodo se ejecutan de arriba abajo y cada una termina antes de la siguiente | Base de la guardia candidata de R-END |
| L-11 | `isExecuted` solo comprueba que el nodo tenga datos de ejecución, y un nodo que devuelve una lista vacía los tiene. Sin `runIndex`, `first()`, `last()` y `all()` seleccionan la ejecución más reciente del nodo, en expresiones y en nodos Code; dentro de ella devuelven, respectivamente, el primer ítem, el último y todos | Ni cuentan ejecuciones ni validan contenido: una guardia basada en ellos no cubre todo R-END |
| L-12 | El Schedule Trigger emite un ítem por cada activación | Permite un origen de la guardia que no depende de «referencia» |

L-2 y L-3 describen la forma de los errores y su enrutamiento con `Continue (using error output)`, configuración que F3a-P2 descartó. La matriz conectada observó que las respuestas HTTP no 2xx y los errores de peticiones ya creadas (`ECONNREFUSED`, timeout y URL con esquema mal formada) llegaron por `Success` en A y B; el error textual previo al envío de la URL sin esquema llegó por `Error`. B-17 mostró además un ítem vacío `{}` por `Success` y el error textual por `Error`, lo que concuerda con L-3 y L-4. El Code conectado se ejecutó dos veces de forma independiente y recibió un ítem en cada ejecución. C y D, con una única salida principal, transmitieron un ítem por escenario ejecutable. En D, aunque `Always Output Data` estaba activado, no apareció un ítem vacío adicional para la URL sin esquema: el error ya ocupaba la salida principal. Estos resultados aportan verificación observacional en n8n de L-2, L-3 y L-4 para los escenarios ejecutados; no prueban todos sus casos posibles ni la ejecución de los adaptadores de WF2. La credencial ausente quedó bloqueada y no pudo probarse.

**Estado de las decisiones de F3a.** «Definida» significa que este documento la fija como contrato; **no** significa cerrada ni verificada: la validación que indica cada fila es alcance de F3b y puede obligar a revisar la decisión. «Pendiente» significa que este documento no elige solución: la decisión se toma, con autorización del autor, y se documenta aquí antes de la actividad que depende de ella. «Recomendada» indica la alternativa que propone el análisis, sin aprobarla. «Bloquea» nombra la actividad que no puede hacerse sin la decisión.

| Id | Decisión | Estado | Efecto |
|---|---|---|---|
| F3a-1 | Reconocimiento estructural de lo que entrega un nodo HTTP Request: respuesta (con cuerpo de texto, número, booleano, `null` o ausente), error (`{ error }` o `{ error, details }`) o no reconocido | Definida; pendiente de validar (M-02, M-04, M-06 a M-09 y M-20) | «Adaptadores a n8n» |
| F3a-2 | Tercer valor de `fallo`, `no_reconocido`, clasificado como `resultado_inesperado` y `detener` | Definida como contrato vigente; para el `PATCH`, sujeta a F3a-P4. Pendiente de validar (M-09 y M-20) | El código de F2b ya lo clasifica así; su oráculo no lo cubre («Errores de n8n y garantía mínima») |
| F3a-3 | `ECONNREFUSED` se clasifica como `comunicacion` | Definida; pendiente de validar (M-07) | `resultado_incierto` y `detener` en la consulta y en el `PATCH`; la forma del ítem de error se captura en F3b |
| F3a-4 | `Response Format: Text`, respuesta completa, `Never Error` y `Execute Once` desactivado en los dos nodos HTTP Request | Definida; pendiente de validar (M-02, M-04 y M-23) | «Salidas y formato de respuesta de los nodos HTTP Request» |
| F3a-5 | Nodos Code en el modo «una vez para todos los ítems» y cardinalidad exacta | Definida; pendiente de validar (M-10 y M-21) | «Adaptadores a n8n» |
| F3a-6 | Correlación del Shipment con su respuesta por la vinculación de ítems; `first()`, `last()` y `all()` prohibidos para datos de una iteración | Definida; pendiente de validar (M-11) | «Correlación entre un Shipment y la respuesta de su `PATCH`» |
| F3a-7 | Nodo «resumen», rama sin bucle y comprobaciones de integridad | Definida; pendiente de validar (M-03, M-10 y M-13 a M-16) | Es el contrato observable; el cableado de «Flujo de nodos de WF2 en n8n» es de referencia |
| F3a-8 | Garantía mínima G1 a G6, incluido el requisito R-END | Definida como requisito; pendiente de validar (M-10, M-16, M-17 y M-22). El mecanismo de R-END no está demostrado (F3a-P3) | «Errores de n8n y garantía mínima» |
| F3a-9 | Una respuesta HTTP 503 real de FastAPI es una prueba obligatoria | Definida; pendiente de ejecutar (M-05 y M-06) | «Integración con n8n (fase F3b)» (sección 14) |
| F3a-10 | Identidad del entorno: digest declarado frente al digest en ejecución | Definida; captura completada y M-01 superada el 2026-12-29: versión, imagen, runtime, motor backend, `typeVersion` del inventario y propiedades de esa exportación registrados; M-23 verificará la exportación final de WF2 | «Identidad del entorno de n8n» |
| F3a-11 | Criterios de cierre separados para F3a, F3b y la preparación para producción | Definida; es documental y no tiene prueba en n8n | «Criterios de cierre de F3a, F3b y de preparación para producción» |
| F3a-P1 | Ubicación del código de adaptación | **Definida** (aprobada por el autor): opción B, `automation/wf2/wf2-n8n-adapters.js`; los adaptadores no se insertan en `wf2-logic.js`. Pendiente de validar (M-19 a M-21) | No bloquea el inicio de F3b («Composición del código de los nodos Code») |
| F3a-P2 | `On Error` y `Always Output Data` de los nodos HTTP Request | **Definida** (aprobada por el autor): `On Error: Continue`, una única salida principal conectada al adaptador y `Always Output Data` desactivado. La matriz M-02 comparó las cuatro combinaciones A-D y conectó las salidas activas a un mismo Code de sondeo. Este Code recibió y devolvió los ítems sin transformarlos: se observaron 65 invocaciones para 64 escenarios HTTP ejecutados. En B-17, con dos salidas conectadas, se produjeron dos ejecuciones independientes del Code; C y D, con una sola salida, produjeron una invocación por escenario ejecutable. D no presentó un ítem vacío adicional pese a tener `Always Output Data` activado. La sonda verifica la transmisión efectiva al Code, pero no la implementación ni la ejecución de los adaptadores de WF2. La exportación de D se conserva en `automation/wf2/test-support/exports/M-02-sonda-http-request-D.json`, con SHA-256 `9e1b5769767a492bb80b5c5e7f177636dc13276af5132409a640034f60ad1aac`; confirma la configuración de esa variante y su conexión principal al Code, pero no acredita A, B ni C. M-02 sigue incompleta y no se declara superada. La configuración definitiva de los nodos HTTP Request se verificará mediante M-23 en la exportación final de WF2. Pendiente de verificar en la exportación (M-23) | No bloquea el inicio de F3b. Sustituye a `Continue (using error output)` de F2a («Salidas y formato de respuesta de los nodos HTTP Request») |
| F3a-P3 | Mecanismo preventivo de R-END: guardia de fin de ejecución (y desde qué nodo), `Always Output Data` en nodos distintos de los HTTP Request, otro mecanismo o una combinación | **Pendiente**; recomendada la guardia desde el Schedule Trigger como parte del mecanismo. No basta sola: no detecta dos ejecuciones de «resumen» ni un contenido inválido. `$node["resumen"].runIndex` detectaría las repeticiones, pero no está documentada (investigada, no adoptada). El ajuste `Always Output Data` de los HTTP Request ya quedó fijado como desactivado por F3a-P2 y esta decisión no lo reabre | Bloquea el cierre de F3b y la preparación para producción. Se decide con M-02, M-03 y M-10 |
| F3a-P4 | Un fallo `no_reconocido` del `PATCH` como `resultado_incierto` en lugar de `resultado_inesperado` | **Pendiente**; recomendado no cambiarlo | Cambiarlo exige modificar la lógica de F2b y registrar evidencia nueva: fuera de F3 sin autorización |
| F3a-P5 | Dónde se escriben las pruebas nuevas que no requieren n8n | **Definida** (aprobada por el autor): `automation/wf2/tests-n8n/`, fuera de `automation/wf2/tests/`; las de `no_reconocido`, con oráculo complementario. Pendiente de implementar en F3b | La huella y el total histórico de 811 pruebas de F2b permanecen intactos («Pruebas nuevas sin n8n») |
| F3a-P6 | Qué propiedades de la exportación se verifican además de las credenciales | **Pendiente** | Depende de la lista de propiedades que registre M-01. Debe quedar decidida y documentada antes de declarar F3b cerrada |
| F3a-P7 | Vigilancia operativa de R-END: detectar desde fuera una ejecución correcta sin un único resumen válido | **Pendiente** | Bloquea la producción (P-04). Complementa a F3a-P3, no la sustituye |
| F3a-P8 | Exclusión entre ejecuciones de WF2 | **Pendiente y bloqueante** | Ya definida en «Concurrencia de ejecuciones de WF2»; F3a no la resuelve |
| F3a-P9 | Límite de espera de bloqueo de `PATCH /api/shipments/{id}/risk` | **Pendiente** | Bloquea la producción (P-03). Definida en «Errores de FastAPI en WF2», párrafo «Timeout y límites de FastAPI y PostgreSQL»; F3a no propone un valor |

**Flujo de nodos de WF2 en n8n.** El flujo de referencia completa la tabla de «Arquitectura de WF2 en n8n» con el nodo Code «resumen» y con los nodos de cableado que necesita:

```text
Schedule Trigger
 → Code «referencia»
 → HTTP Request (GET) ──(salida principal)──→ Code «validación»
 → condicional según la salida de «validación»
      ├ accion = detener ───────────────────────────→ Stop And Error
      ├ accion = continuar y para_calcular vacía ───→ Code «resumen»
      └ accion = continuar y para_calcular no vacía → división de para_calcular en ítems → Loop Over Items (lote de 1)
            salida loop → Code «cálculo» → HTTP Request (PATCH) ──(salida principal)──→ Code «clasificación»
                       → condicional según accion: detener → Stop And Error ; continuar → vuelve a Loop Over Items
            salida done → Code «resumen»
```

- «validación» valida la lista completa antes de que el flujo llegue a Loop Over Items: ningún `PATCH` precede a esa validación.
- Los nodos condicionales, la división en ítems y Stop And Error son cableado: no contienen reglas de WF2 y no son fragmentos canónicos («Arquitectura de WF2 en n8n»). Su tipo concreto es de referencia: otro cableado es válido si cumple los escenarios de «Escenarios de F3a», y se documenta aquí antes de implementarse.
- Loop Over Items procesa un Shipment por iteración (lote de 1) y cada iteración devuelve al bucle exactamente un ítem: la salida de «clasificación» con acción `continuar`. Una acción `detener` no vuelve al bucle: termina la ejecución en Stop And Error.
- «resumen» se alcanza solo cuando la pasada termina sin detenerse, desde la rama sin Shipments válidos o desde la salida `done`; nunca desde una acción `detener`. Contiene el fragmento `clasificacion` y ejecuta `resumir`.
- Los `PATCH` son secuenciales: ningún nodo los agrupa ni los ejecuta en ramas paralelas. WF2 no reintenta ninguna llamada.

**Salidas y formato de respuesta de los nodos HTTP Request.** Además de lo definido en «Configuración de las llamadas HTTP», los dos nodos HTTP Request:
- entregan la respuesta completa con el cuerpo en modo texto (`Include Response Headers and Status` y `Response Format: Text`). Cada opción tiene un efecto distinto, según el código fuente leído y pendiente de M-02:
  - la respuesta completa reúne código, cabeceras y cuerpo en un solo ítem, y con ella una lista JSON no se divide en ítems, tampoco con formato `JSON` (L-6): la cardinalidad no depende de `Text`;
  - `Text` evita que un cuerpo que no es JSON se convierta en un error sin código (L-6) y deja la clasificación al adaptador. **No garantiza que el cuerpo llegue como texto**, porque los primitivos no se convierten, **ni que sea el enviado por el servidor** (L-5);
  - la documentación general de n8n describe la división de listas sin distinguir estos casos; no se toma como garantía para la versión 4.5 en 2.34.4;
- conservan `Never Error`, el timeout de 30.000 ms, la ausencia de reintentos y de redirecciones (decisiones de F2a, «Configuración de las llamadas HTTP»);
- tienen `On Error: Continue`, con una única salida principal conectada al adaptador de su nodo Code, y `Always Output Data` desactivado (F3a-P2). Por esa salida llegan las respuestas y los errores, y el adaptador los distingue por su estructura;
- no tienen activado `Execute Once`, que procesaría solo el primer ítem y ocultaría una violación de cardinalidad;
- construyen la URL y el body del `PATCH` solo con el ítem de entrada de su propio nodo: `shipment_id` en la ruta y `{ "delay_risk_score": <número> }` en el body, con el valor que entregó «cálculo» («Contrato de datos de los fragmentos de WF2»), sin leer otros nodos.

**Adaptadores a n8n.** Un adaptador es el código que un nodo Code añade a su fragmento canónico para leer lo que n8n le entrega, construir la entrada de la función de entrada, llamarla y devolver ítems de n8n. No contiene reglas de WF2 (están en el fragmento), no realiza HTTP, no accede a credenciales, no lee el reloj y no contiene secretos («Arquitectura de WF2 en n8n»). Contrato común:
- Todos los nodos Code de WF2 se ejecutan en el modo «una vez para todos los ítems», para que el adaptador vea cuántos ítems recibe, y devuelven exactamente un ítem por invocación, cuyo `json` es la salida de la función de entrada, sin propiedades añadidas.
- Los instantes y las duraciones viajan como cadenas decimales («Convenciones de datos»).
- Un adaptador construye la `llamada` campo a campo. Nunca copia cabeceras, la URL, un objeto de error ni credenciales.
- Un nodo Code que recibe una entrada que no es la suya (por ejemplo, un ítem que no es un Shipment válido en «cálculo», cuya función no repite la validación) falla: no continúa con datos que no puede interpretar.

*Cardinalidad.* La cardinalidad solo se comprueba dentro del adaptador cuando el nodo Code se ejecuta:

| Situación | ¿Se ejecuta el nodo Code? | Tratamiento |
|---|---|---|
| El nodo HTTP Request no emite ningún ítem por ninguna salida | No | El adaptador no puede registrarlo. Es un caso que la configuración debe impedir y que las pruebas de F3b buscan explícitamente («Errores de n8n y garantía mínima», R-END) |
| Emite un ítem vacío o con una estructura no reconocida | Sí | `fallo: no_reconocido` |
| Emite un ítem de respuesta o de error reconocido | Sí | Reconocimiento y clasificación (más abajo) |
| Emite más de un ítem en la misma ejecución del nodo Code | Sí | `fallo: no_reconocido`: es una violación de configuración, no una respuesta |
| Emite ítems por dos salidas conectadas al mismo nodo Code (posible en las configuraciones comparativas A y B de M-02, no en la adoptada) | Sí, una vez por cada salida (L-4) | Contar los ítems recibidos no lo detecta. La configuración adoptada lo impide al tener una sola salida (F3a-P2); M-23 la verifica en la exportación |

*Reconocimiento.* El adaptador reconoce el ítem único por su estructura, no por la salida por la que llegó:
- **Respuesta**, si y solo si: el `json` del ítem es un objeto; su campo de código HTTP es un número entero (cualquier entero: no se limita a 100–599 ni se convierte un texto, de modo que un entero inesperado sigue siendo una respuesta y se clasifica como «cualquier otro código»); su campo de cuerpo es un texto, un número, un booleano o `null`, o no está (cuerpo vacío, L-5); su campo de cabeceras es un objeto (se descarta); no tiene ninguna propiedad de error; y todas sus propiedades están en el conjunto que se capturó para una respuesta.
- **Error**, si y solo si: tiene la propiedad de error del nodo, no tiene los campos de código ni de cuerpo de una respuesta a su nivel y todas sus propiedades están en el conjunto que se capturó para un error. Según el código hay dos formas: `error` de texto sin `details`, para lo que el nodo lanza antes de crear la petición (L-3), y `error` con `details`, para los errores de una petición ya creada (L-2). `details` puede ser `null`; cuando es un objeto, sus campos `httpCode` y `body` no prueban que hubiera una respuesta HTTP y no convierten el ítem en una respuesta. El reconocimiento no exige `details` ni que sea un objeto, no usa `details.httpCode` ni `details.body` y no exige que `error` tenga `message`. La lista de errores reconocidos se aplica a `error.code` (y, para el timeout, también a su mensaje): un `error` de texto no tiene `code` y siempre es `no_reconocido`. Nada de `details` pasa a la `llamada` ni a un registro.
- **No reconocido**, todo lo demás: un ítem vacío, una forma híbrida, un código que no es entero, un cuerpo que es un objeto o un array y cualquier propiedad desconocida.

La matriz M-02 observó y registró en el README las propiedades de primer nivel de las respuestas HTTP y de los errores producidos por el HTTP Request en los escenarios ejecutables. El Code de sondeo estaba conectado a las salidas activas y devolvió los ítems recibidos mediante `return $input.all()`: se verificaron 65 invocaciones para 64 escenarios HTTP ejecutados, incluida la doble ejecución independiente de B-17. Esto acredita la transmisión de los ítems al Code, pero no prueba la entrada, salida ni ejecución de los adaptadores de WF2 ni la interpretación de las estructuras por esos adaptadores. Tampoco se registraron sistemáticamente los estados finales por escenario ni se versionaron los datos de ejecución saneados. Se conserva la exportación de la sonda correspondiente a D en `automation/wf2/test-support/exports/M-02-sonda-http-request-D.json`, con SHA-256 `9e1b5769767a492bb80b5c5e7f177636dc13276af5132409a640034f60ad1aac`; no documenta las otras tres configuraciones. La exportación D queda conservada como evidencia versionada; siguen pendientes la conservación de los datos de ejecución saneados y la verificación completa y versionada de los conjuntos de propiedades en las pruebas restantes de F3b.

*Cuerpo.* `cuerpo` depende del tipo de la propiedad de cuerpo del ítem. El adaptador no usa el `Content-Type` («Contrato de datos de los fragmentos de WF2», `llamada`).

| Propiedad de cuerpo en el ítem | `cuerpo` de la `llamada` |
|---|---|
| Texto | Una sola interpretación JSON del texto completo: su valor si es JSON; si no, el texto sin modificar |
| Número, booleano o `null` | Ese mismo valor, sin convertirlo a texto ni reinterpretarlo |
| Ausente o `undefined` (cuerpo vacío) | `""` |
| Objeto o array | Ninguno: el ítem es `no_reconocido`, porque con `Text` el nodo los entrega como texto y recibirlos así es una violación de configuración |

`null` y ausente son distintos: `null` es un cuerpo JSON `null`; ausente, un cuerpo sin contenido. Sin la regla del cuerpo ausente, un 3xx, un 204 o un 500 vacíos perderían su código y un 5xx del `PATCH` dejaría de ser `resultado_incierto`. Las funciones de F2b ya admiten estos valores sin cambios: en un 200 que no trae la lista o el objeto esperados dan `error_de_contrato`. M-02 captura qué entrega el nodo.

El texto que recibe el adaptador no es necesariamente el que envió el servidor (L-5). El contrato no compara textos y la tolerancia de 1e-9 no cambia. Limitación conocida: un cuerpo que es una cadena JSON cuyo contenido también es JSON (una lista, un objeto, un número o `null`) se interpretaría dos veces; FastAPI no responde así y M-04 registra el caso.

*`llamada` que produce el adaptador.*

| Estructura reconocida | `llamada` |
|---|---|
| Respuesta | `{ "tipo": "respuesta", "codigo_http": <entero>, "cuerpo": <valor JSON o texto> }` |
| Error de la lista de errores reconocidos («Errores de n8n y garantía mínima») | `{ "tipo": "fallo", "fallo": "timeout" }` o `{ "tipo": "fallo", "fallo": "comunicacion" }` |
| Error no incluido en esa lista, estructura no reconocida o cardinalidad distinta de 1 | `{ "tipo": "fallo", "fallo": "no_reconocido" }` |

*Adaptador del `GET` («validación»).* Recibe lo que entregan las salidas del nodo HTTP Request del `GET` y lee `referencia_us` de la salida del nodo «referencia», que se ejecutó una vez y produjo un ítem (si no, el nodo falla). Aplica la cardinalidad y el reconocimiento, construye `{ "referencia_us": <instante>, "consulta": <llamada> }`, llama a `validar` y devuelve su salida como único ítem.

*Adaptador del `PATCH` («clasificación»).* Recibe lo que entregan las salidas del nodo HTTP Request del `PATCH` y obtiene el `shipment_id` y el `delay_risk_score` enviados del ítem de «cálculo» que originó la petición («Correlación entre un Shipment y la respuesta de su `PATCH`»). Aplica la cardinalidad y el reconocimiento, construye `{ "shipment_id": <texto>, "delay_risk_score_enviado": <número>, "llamada": <llamada> }`, llama a `clasificar` y devuelve su salida como único ítem.

*Otros adaptadores.* «referencia» devuelve la salida de `referencia()`. «cálculo» llama a `calcular` con el Shipment válido recibido. «resumen» se describe en «Estado acumulado de la pasada».

**Errores de n8n y garantía mínima.** No todo fallo de n8n llega al adaptador como un ítem, y WF2 no promete convertir todos en un registro canónico. Se distinguen cuatro familias:

| Familia | Ejemplos | Tratamiento |
|---|---|---|
| A. n8n entrega el fallo como un ítem | `ECONNREFUSED`, un timeout | Se reconoce por estructura; si está en la lista de errores reconocidos es `comunicacion` o `timeout`; si no, es `no_reconocido` |
| B. El fallo interrumpe el nodo antes de emitir un ítem propio | Un error lanzado fuera del manejo propio del nodo | No hay respuesta que interpretar. Según su configuración de error, n8n puede terminar la ejecución como fallida o pasar al nodo siguiente datos que no son una respuesta (L-9), que se tratan como `no_reconocido`. F3b comprueba cuál ocurre; este contrato no promete un registro canónico. Muchos errores previos al envío no son de esta familia: el nodo los captura y los emite como ítem (L-3) |
| C. Ocurre antes de enviar la petición | Una credencial inexistente, una URL o un body inválidos, una conexión que no llega a establecerse | La petición no llega a FastAPI. n8n no siempre distingue este caso y WF2 no lo supone en su clasificación |
| D. No puede conocerse si FastAPI recibió o aplicó la petición | Un timeout, una conexión cerrada después de enviarla, un corte durante la respuesta; también un 5xx recibido | `timeout` y `comunicacion` reconocidos y, en el `PATCH`, un 5xx distinto de 503 son `resultado_incierto`; un 503 y cualquier otro fallo siguen «Categorías y acciones» |

*Lista de errores reconocidos.* Un error de la familia A se clasifica con una lista cerrada y respaldada por datos capturados, con rechazo por defecto: lo que no está en la lista es `no_reconocido`, nunca `timeout` ni `comunicacion` por analogía. Entradas iniciales: `ECONNREFUSED` es `comunicacion` y `ECONNABORTED` con un mensaje de timeout es `timeout`. Cualquier otro error (por ejemplo, `ECONNRESET`, un fallo de DNS, `ETIMEDOUT` o un error TLS, que el autor no informó haber capturado) se añade solo después de capturarlo en la versión fijada y de aprobar su fila en este documento.

*`ECONNREFUSED`.* Se clasifica como `comunicacion`, es decir, `resultado_incierto` y `detener` en la consulta y en el `PATCH`, igual que cualquier error de comunicación («Categorías y acciones»). La clasificación no afirma que la petición llegara o no a FastAPI: `resultado_incierto` significa que WF2 no asume que el score quedó persistido ni que no. La estructura del ítem de error y la prueba con FastAPI real caído se capturan en F3b.

*`no_reconocido`.* Es un tercer valor de `fallo` («Contrato de datos de los fragmentos de WF2»): el nodo no entregó una respuesta ni un error reconocido. Se clasifica como `resultado_inesperado` y `detener` en la consulta y en el `PATCH`, sin `codigo_http`. El `motivo` de esos registros es el texto explicativo que ya produce F2b y no es contrato.

*Compatibilidad con F2b: el código sí, el oráculo no.* `validar` y `clasificar` ya clasifican así cualquier `fallo` distinto de `timeout` y `comunicacion`, de modo que F3a no cambia `wf2-logic.js`. Las pruebas de F2b ejercitan esa rama con un valor genérico fuera de contrato y ninguna usa `no_reconocido`. **El oráculo independiente de F2b no valida este valor:** trata cualquier `fallo` como `resultado_incierto`, así que ante `no_reconocido` discrepa del código, en la consulta y en el `PATCH`. La evidencia y la huella de F2b no lo cubren, y las filas `no_reconocido` de las tablas de categorías, añadidas por F3a, no forman parte del criterio de cierre de F2b.

*Cómo se probará en F3b.* Con archivos nuevos, sin modificar `wf2-logic.js`, el oráculo ni las pruebas históricas: un oráculo complementario que dé `resultado_inesperado` para `no_reconocido` y delegue lo demás en el histórico, y pruebas de `validar`, `clasificar` y la pasada con ese valor. Van en `automation/wf2/tests-n8n/` (F3a-P5, «Pruebas nuevas sin n8n»), fuera de `automation/wf2/tests/`, porque la matriz de F2b ejecuta todo `*.test.js` de esa carpeta y un archivo nuevo cambiaría sus 811 pruebas.

*Qué puede afirmarse.* En el `GET` no hay lista; no se sabe si la petición llegó, pero la lectura no tiene efectos: registro de `consulta` y ningún `PATCH`. En el `PATCH` no se sabe si la petición llegó, si el score quedó persistido ni, por tanto, si FastAPI intentó publicar `risk_alert`: registro de `actualizacion` con `actualizado` en `false`, la pasada se detiene sin `resumen` y la siguiente ejecución vuelve a calcular. **`resultado_inesperado` no afirma que el score no se persistiera:** un `PATCH` que detiene la pasada sin `codigo_http` deja la persistencia sin determinar. Las causas son heterogéneas: un error previo al envío, un error posterior al envío que aún no está en la lista (por ejemplo, `ECONNRESET`), una respuesta con una forma no capturada (que pudo ser un 200 aplicado) o una cardinalidad distinta de 1.

*Alternativas de F3a-P4* (la acción es `detener` en todas salvo que se indique lo contrario):

| Alternativa | Consecuencias |
|---|---|
| Mantener `resultado_inesperado` (vigente, recomendada) | No cambia F2b ni su evidencia. La categoría no expresa la incertidumbre; la expresa la regla anterior. Un error posterior al envío que se capture puede añadirse a la lista como `comunicacion` sin tocar F2b |
| `resultado_incierto` solo para el `PATCH` | La categoría expresa la incertidumbre. Exige cambiar `clasificar`, la tabla de categorías y la evidencia de F2b; el oráculo histórico seguiría discrepando en el `GET` |
| Que el adaptador lo entregue como `comunicacion` | Descartada: clasifica por analogía, contra la lista cerrada y G3, y llamaría error de comunicación a un error de credencial |

*Garantía mínima.* Cualquiera que sea el fallo, el workflow cumple:
- **G1.** Un resultado que no puede clasificarse canónicamente no continúa: no se envía ningún `PATCH` posterior, no se emite el resumen y la ejecución debe terminar como fallida (G4).
- **G2.** Tras una acción `detener`, un ítem no reconocido o una violación de cardinalidad, de correlación o de integridad, no se envía ningún `PATCH`.
- **G3.** No se afirma lo que no se sabe: cada resultado recibe la categoría de «Categorías y acciones». `resultado_incierto` se reserva para un `timeout` o un error de comunicación reconocidos y, en el `PATCH`, para un 5xx distinto de 503; un fallo no reconocido nunca se presenta como timeout ni como comunicación.
- **G4.** **R-END (requisito de aceptación).** Ninguna ejecución de WF2 termina como correcta sin un único resumen válido: el nodo «resumen» se ejecuta una sola vez y entrega exactamente un ítem, que es un `resumen` válido («Resumen (`resumen`)» y «Resumen de la pasada»). El requisito está definido; **ningún mecanismo demostrado lo garantiza** («R-END: garantía lógica y garantía operativa»).
- **G5.** Ningún registro, resumen o mensaje de Stop And Error contiene cabeceras, credenciales, la URL ni un objeto de error sin procesar.
- **G6.** Cuando no hay registro canónico, el error nativo de n8n es el diagnóstico de la ejecución fallida.

**R-END: garantía lógica y garantía operativa.**

*Garantía lógica, bajo premisas.* Si cada nodo que recibe un ítem entrega al menos uno por una salida conectada, todo camino desde «referencia» termina en «resumen», en Stop And Error o en un nodo que falla. Si además lo entrega por una sola salida y «resumen» solo recibe los dos caminos excluyentes del flujo, se ejecuta una sola vez. Son premisas sobre n8n y sobre el cableado, no hechos comprobados, y no dicen nada sobre el contenido del resumen.

*Dónde puede romperse en silencio.* Un nodo que no entrega ningún ítem termina su rama, y la ejecución puede acabar como correcta sin que ningún nodo de WF2 lo detecte:
- un HTTP Request sin ítems (según L-1, el código no muestra ese camino);
- un ítem que sale por una salida sin conectar; por ejemplo, la de error de un HTTP Request configurado con `Continue (using error output)`, contra F3a-P2 (L-3);
- un nodo Code o de cableado que devuelve cero ítems por un defecto;
- dentro del bucle, cualquier nodo que no devuelva su ítem: no hay `done` y quedan Shipments sin procesar (L-8);
- una salida `done` sin ítems;
- «resumen» ejecutado que no entrega ningún ítem, entrega varios o entrega un contenido inválido, o ejecutado dos veces: en todos los casos figura como ejecutado (L-11).

*Qué hace cada ajuste.* `On Error` decide si un fallo continúa como ítem y por qué salida; no crea ítems cuando no hay fallo. `Always Output Data` solo actúa sobre el nodo que lo tiene y solo mira su salida principal (L-4): no cubre los demás nodos ni `done`.

- *Configuración adoptada en los dos HTTP Request (F3a-P2):* `Continue`, una única salida conectada al adaptador y `Always Output Data` desactivado.
- *Configuraciones comparativas de M-02, no adoptadas:* con `Continue (using error output)` (A y B) se conectaron las dos salidas al mismo Code para no perder ítems. En B, con `Always Output Data` activado, la URL sin esquema (B-17) produjo un ítem vacío `{}` por `Success` y el error textual por `Error`. El Code recibió ambos ítems en dos ejecuciones independientes (`Run 1 of 2` y `Run 2 of 2`), lo que confirma que un nodo posterior conectado a ambas salidas puede ejecutarse dos veces por un mismo escenario. La credencial ausente no pudo ejecutarse en la matriz ampliada. D, también con `Always Output Data` activado pero con una sola salida, no presentó un ítem vacío adicional.

*Mecanismo candidato: guardia de fin de ejecución.* Una segunda rama que sale del **Schedule Trigger**, situada por debajo de la principal, con un condicional que conduce a Stop And Error cuando no se cumple `$('resumen').isExecuted && $('resumen').all().length === 1`. Con `executionOrder: v1` se ejecutaría después de la rama principal, también si esta terminó en silencio (L-10). Es cableado, sin nodos Code. No forma parte del flujo de referencia mientras F3a-P3 siga pendiente y **no se ha ejecutado en n8n**.

*Origen de la guardia.*

| Origen | Si «referencia» no entrega ítems | Valoración |
|---|---|---|
| «referencia» | La guardia tampoco se ejecuta y la ejecución puede terminar como correcta sin «resumen» | Insuficiente para R-END |
| Schedule Trigger | La guardia se ejecuta y hace fallar la ejecución | Recomendado. Depende de L-12; si hay más disparadores, cada uno conecta con las dos ramas |

*Qué comprueba la condición.* `isExecuted` responde solo si «resumen» tiene datos de ejecución. `all()` devuelve todos los ítems de una sola ejecución, la más reciente (L-11), así que `all().length === 1` dice que **esa** ejecución entregó un ítem. Ninguna parte cuenta las ejecuciones ni mira el contenido. La condición se evaluó fuera de n8n, con el motor de expresiones de `n8n-workflow` 2.34.2 y datos de ejecución sintéticos (README de `automation/`):

| Caso de «resumen» | Condición | ¿La guardia detecta el incumplimiento de R-END? |
|---|---|---|
| No ejecutado | Falsa | Sí |
| Una ejecución sin ítems | Falsa | Sí |
| Una ejecución con dos ítems | Falsa | Sí |
| Una ejecución con un ítem válido | Verdadera | No hay incumplimiento |
| Una ejecución con un ítem inválido | Verdadera | **No** |
| Dos ejecuciones de un ítem cada una | Verdadera | **No** |
| Primera ejecución sin ítems y última con uno | Verdadera | **No** |
| Primera ejecución con un ítem y última sin ninguno | Falsa | Sí |

*Lectura desde otra rama.* La guardia evalúa la expresión en una rama que no pasa por «resumen».
- **Inspección estática (`n8n@2.34.4`).** `all()` obtiene el índice de salida con `getNodeConnectionIndexes(...)` y usa `0` cuando no encuentra esa conexión (`sourceIndex ?? 0`). Que el nodo que evalúa esté en una rama distinta de la de «resumen» no provoca, por sí solo, un error de conexión al llamar a `$('resumen').all()`: la lectura usa la salida `0`.
- **Pendiente.** Comprobarlo con el workflow exportado en una instancia real y desechable de n8n (M-10, caso (f)). La evaluación sintética de la tabla anterior no sustituye esa comprobación.

Esta precisión no convierte la guardia en una garantía de integridad.

*Lo que no cubre.*
- **Dos ejecuciones.** La condición candidata no las cuenta. Existe en el código una propiedad que permite detectarlas, pero no está documentada (ver «Alternativa investigada»). Sin ella, que no ocurran depende de que «resumen» solo reciba los dos caminos excluyentes del flujo, lo que se compara en la exportación (M-23) y sigue descansando en las premisas anteriores.
- **Contenido.** La guardia candidata `$('resumen').isExecuted && $('resumen').all().length === 1` no verifica el contenido del resumen ni repite reglas de WF2 en el cableado. La validez es contrato del nodo «resumen», que no puede protegerse de un defecto propio. V-4 y M-13 a M-15 comprueban su comportamiento normal y los resúmenes válidos; no sustituyen el escenario de M-10 que inyecta un resumen inválido. M-10 mantiene el requisito de que una ejecución con un resumen inválido no termine como correcta. El mecanismo que garantice ese comportamiento sigue pendiente de F3a-P3.

*Alternativa investigada: `$node["resumen"].runIndex` (no adoptada).* Condición evaluada: `$('resumen').isExecuted && $node["resumen"].runIndex === 0 && $('resumen').all().length === 1`.
- **Qué es.** En `n8n@2.34.4`, la sintaxis anterior `$node["nombre"]` expone `runIndex`: el índice de la última ejecución registrada del nodo (las registradas menos una), o `-1` si no hay datos. No es `$runIndex`, que se refiere al nodo que evalúa, y `$('resumen')` no tiene esa propiedad.
- **Qué añade.** En una prueba sintética con el motor de ejecución `n8n-core` 2.34.2, el nodo IF 2.3 de la etiqueta y los motores de expresiones `legacy` y `vm`, con los mismos resultados en ambos, fue falsa en tres casos en los que la condición candidata era verdadera: dos ejecuciones de un ítem, tres ejecuciones de un ítem, y una primera sin ítems seguida de otra con uno. Los reintentos de un nodo (`retryOnFail`) no suman entradas en `runData`. Arnés: `automation/investigacion-runindex/`.
- **Qué sigue sin cubrir.** Un ítem inválido. Tampoco una invocación que no deje datos de ejecución, como la de un nodo que devuelve `null`; según el código, el nodo Code devuelve siempre una lista, así que no se espera en «resumen».
- **Riesgo.** La documentación oficial vigente en la fecha de la etiqueta no menciona `$node`, y el editor de esa versión no lo declara ni lo autocompleta. No se encontró una marca de obsolescencia, pero tampoco una garantía de que `runIndex` se mantenga. Depende además de que `runData` siga guardando una entrada por ejecución.
- **Valoración.** Funciona, pero es frágil: no es contrato ni se recomienda adoptarla sin una decisión expresa en F3a-P3. No se ha ejecutado en una instancia de n8n.

*De qué supuestos sigue dependiendo.*
- Que la instancia se comporte como el código leído, con `executionOrder: v1` configurado (con otro valor el orden de las ramas cambia, L-10) y con el motor de expresiones predeterminado, `legacy` (`vm` es experimental).
- Que la guardia quede por debajo de la rama principal y que la exportación y la importación conserven posiciones y conexiones.
- Que el disparador entregue su ítem (L-12) y que cada disparador del workflow conecte con las dos ramas.
- Que la ejecución llegue hasta la guardia: una cancelada o interrumpida no la ejecuta.

*Conclusión.* La guardia candidata cubre que «resumen» no se ejecute y la cardinalidad de su última ejecución, **no todo R-END**. No hay un mecanismo preventivo demostrado que cubra el requisito completo: F3a-P3 sigue pendiente.

*Estado.* Queda definido documentalmente: el requisito, los casos de ruptura, la conexión de todas las salidas, los límites de la guardia candidata y las pruebas. Exige verificación en una instancia de n8n cuya versión se haya capturado (M-01): las premisas, el efecto de cada ajuste y el origen y la expresión de la guardia (M-02, M-03 y M-10), y un mecanismo para los casos que la guardia no detecta. Hasta entonces R-END no se declara cumplida, F3b no puede cerrarse y WF2 no se activa en una instancia real ni compartida (además, F3a-P7 y P-04).

**Correlación entre un Shipment y la respuesta de su `PATCH`.** «clasificación» necesita, junto con la respuesta, el `shipment_id` y el `delay_risk_score` que realmente se enviaron en esa iteración. Se obtienen del ítem de «cálculo» que originó la petición, por la vinculación de ítems de n8n (en un nodo Code, `itemMatching` sobre el único ítem recibido), nunca de la respuesta del `PATCH` ni de una posición. `first()`, `last()` y `all()` de un nodo anterior no se usan para datos de una iteración: leen una ejecución concreta del nodo, no la vinculada al ítem recibido. La referencia de expresiones de n8n indica que sin `runIndex` toman la primera ejecución; el código de la versión fijada selecciona la más reciente (L-11). El contrato no depende de ninguno de los dos valores. Si la vinculación no está disponible, el nodo falla y no continúa con datos de otro Shipment (G1). Los nodos que se ejecutan una sola vez por pasada («referencia» y «validación») pueden leerse con `first()` solo si el adaptador comprueba que el nodo se ejecutó y produjo un ítem. Que la vinculación atraviesa el nodo HTTP Request, también cuando devuelve un ítem de error, se comprueba en F3b (M-11).

**Estado acumulado de la pasada.** La pasada no guarda estado en `staticData` ni en variables globales de n8n, que persisten entre ejecuciones. Los datos que necesita el resumen se obtienen así:

| Dato | Lo produce | Dónde vive | Cómo llega a «resumen» |
|---|---|---|---|
| `referencia_us` | «referencia» | Su ítem y cada Shipment válido | Ya viaja en `para_calcular` |
| `recibidos`, `omitidos` y registros de omisión | `validar` | Ítem de «validación» | Lectura por el nombre del nodo |
| Shipments válidos | `validar` | `para_calcular` y los ítems del bucle | Uno por iteración |
| Resultado de cada `PATCH` | `clasificar` | Salida de «clasificación» | Ítems de la salida `done` |
| Condición de detención | `clasificar` o `validar` | Registro y Stop And Error | No hay resumen |
| Resumen | `resumir` | Salida de «resumen» | — |

«resumen» lee la salida de «validación» (que se ejecutó una vez y produjo un ítem) para `recibidos`, `omitidos` y `para_calcular`. Si `para_calcular` está vacía, `resultados` es una lista vacía; si no, son los ítems que recibe de la salida `done`. Antes de llamar a `resumir` comprueba que: (1) hay tantos `resultados` como elementos en `para_calcular`; (2) la sucesión de `shipment_id` de sus registros es igual, en el mismo orden, a la de `para_calcular`; (3) todos tienen `accion` igual a `continuar`; y después de llamarla, (4) se cumplen las dos igualdades de «Resumen de la pasada». Si una comprobación falla, el nodo falla y no emite `resumen`. Estas comprobaciones son del adaptador y no cambian `resumir`. F3a no supone el contenido de la salida `done`: lo determinan las sondas de M-03 antes de fijar la forma exacta de este nodo.

**Escenarios de F3a.**

| Escenario | Ruta | Ejecución | `PATCH` / «clasificación» / «resumen» | `resumen` |
|---|---|---|---|---|
| A. Lista vacía | «validación» → condicional → «resumen» | Correcta | 0 / 0 / 1 | Cuatro contadores en cero |
| B. Todos los Shipments omitidos por sus datos | Ídem | Correcta | 0 / 0 / 1 | `recibidos` igual a `omitidos`; `patch_intentados` y `actualizados` en cero |
| C. Algunos válidos y otros omitidos | Bucle y salida `done` | Correcta; los 400 y 404 no la hacen fallar | n / n / 1 | Los de «Resumen de la pasada» |
| D. Detención durante un `PATCH` | Stop And Error | Fallida | k / k / 0 | Ninguno |
| E. Detención de la consulta o de la validación | Stop And Error | Fallida | 0 / 0 / 0 | Ninguno |
| F. Fallo no reconocido, incluida una cardinalidad distinta de 1 en lo que entrega un HTTP Request | Stop And Error | Fallida | En el `PATCH`, k / k / 0; en la consulta, 0 / 0 / 0 | Ninguno |
| G. Correlación o integridad violadas, o un nodo anterior sin su ítem | Falla del nodo | Fallida | ≥ 0 / — / 0 | Ninguno |
| H. Un nodo no entrega ningún ítem | La rama termina sin «resumen» | Debe ser fallida (R-END); **no demostrado** (F3a-P3) | ≥ 0 / — / 0 | Ninguno |
| I. «resumen» se ejecuta dos veces o entrega un resumen inválido | La guardia candidata no lo detecta | Debe ser fallida (R-END); **sin mecanismo** (F3a-P3) | — / — / ≥ 1 | Repetido o inválido |

**Composición del código de los nodos Code.** El código de cada nodo Code de WF2 se compone de su fragmento canónico, tomado de `automation/wf2/wf2-logic.js`, y de su adaptador, tomado de `automation/wf2/wf2-n8n-adapters.js` (F3a-P1, opción B). Los adaptadores no se insertan en `wf2-logic.js`, para preservar la lógica canónica de F2b, sus pruebas estructurales y su evidencia. El archivo de adaptadores se crea en F3b y todavía no existe. Como `wf2-logic.js`, no está pensado para ejecutarse entero.

*Correspondencia.* Hay cinco nodos Code y cinco adaptadores, uno por nodo; «resumen» reutiliza el fragmento `clasificacion`:

| Nodo Code | Fragmento de `wf2-logic.js` | Adaptador de `wf2-n8n-adapters.js` |
|---|---|---|
| «referencia» | `referencia` | `referencia` |
| «validación» | `validacion` | `validacion` |
| «cálculo» | `calculo` | `calculo` |
| «clasificación» | `clasificacion` | `clasificacion` |
| «resumen» | `clasificacion` | `resumen` |

*Marcas y extracción.* Cada adaptador va entre las líneas `// ==== ADAPTADOR <nombre> ====` y `// ==== FIN ADAPTADOR <nombre> ====`, donde `<nombre>` es exactamente el de la columna «Adaptador de `wf2-n8n-adapters.js`» de la tabla anterior, no el del nodo ni el del fragmento. El archivo contiene exactamente esos cinco bloques, en el orden de la tabla y sin anidar; fuera de ellos solo hay comentarios y líneas en blanco. Fragmentos y adaptadores se extraen con la misma regla: el archivo se divide en líneas por LF y de cada línea, incluida la última, se descarta un CR final; una marca es una línea completa e idéntica a la indicada; el texto es el de las líneas comprendidas entre la apertura y el cierre, sin incluirlas, unidas con un LF entre línea y línea, sin añadir uno después de la última. Cada adaptador es autocontenido: no usa `require` ni `import` ni hace referencia a otro adaptador, y declara las funciones auxiliares que usa, aunque se repitan.

*Separador y composición.* El código del nodo es exactamente el fragmento, seguido del separador `\n\n` (dos caracteres LF, que terminan la última línea del fragmento y dejan una línea en blanco), seguido del adaptador. No se añade nada antes del fragmento ni después del adaptador, y las marcas no forman parte del texto compuesto. Ese texto es el que exigen «Fuente canónica», «Código real de los nodos» (sección 14) y la Definition of Done.

F3b exige estas comprobaciones, que las pruebas de F2b no cubren:
- **V-1, fragmento.** El texto del fragmento en el nodo es exactamente el que se extrae de `wf2-logic.js` entre las marcas del fragmento que la tabla asigna a ese nodo, y el archivo no cambió desde la base de F3b.
- **V-2, adaptador.** El texto del adaptador en el nodo es exactamente el que se extrae de `wf2-n8n-adapters.js` entre las marcas del adaptador de ese nodo; solo usa la API de n8n que este documento admite y las funciones de entrada del fragmento; no declara nombres que colisionen con los del fragmento.
- **V-3, composición.** El código de cada nodo Code de la exportación es exactamente el que resulta de «Separador y composición», y el conjunto de nodos Code de la exportación es el de las tablas de este documento, ni más ni menos. Si n8n altera el texto al exportarlo, se documenta con evidencia y no se supone.
- **V-4, ejecución.** El texto compuesto se ejecuta con una simulación de la API de n8n construida con los datos de entrada capturados, incluidos los de estructura no reconocida, y da los resultados esperados.
- **V-5, ausencia de HTTP y secretos.** Ningún nodo Code contiene HTTP, acceso a credenciales, acceso al entorno, `require`, URLs ni el valor de un secreto, y se ejecuta sin esas facilidades.
- **V-6, configuración del nodo.** El modo de ejecución, el `typeVersion` y `Execute Once` de cada nodo son los que supone su adaptador.

**Identidad del entorno de n8n.** «Versión de n8n» exige una versión exacta con evidencia. F3a distingue tres identidades, que se registran en el README antes de dar por válido un resultado de integración:

| Identidad | Qué es | Evidencia |
|---|---|---|
| Versión de n8n | La versión que ejecuta la instancia, capturada en ella. En la instancia aislada está capturada `2.34.4` (CLI dentro del contenedor, README de `automation/`); M-01 quedó superada el 2026-12-29 mediante el inventario temporal; M-23 verificará los nodos y propiedades de la exportación final de WF2 | Pantalla Settings/About o CLI, en la propia instancia |
| Imagen | La referencia declarada para la instancia aislada (con su digest, si lo declara) y la imagen que usa el contenedor en ejecución: su digest de repositorio (`RepoDigests`) y su identificador local (`Id`) | Inspección de la imagen y del contenedor en ejecución |
| `typeVersion` de los nodos | El de cada nodo de la exportación, no solo el del HTTP Request (4.5 en lo informado) | La exportación del workflow |

El digest declarado se compara con el digest de repositorio de la imagen en ejecución; nunca con el identificador local, que es otra identidad. Si la referencia declarada no incluye digest, se registra «sin digest declarado» y el de ejecución se registra igualmente. Una diferencia, o un dato sin registrar, invalida los resultados de integración hasta corregirla. Los datos de prueba capturados y los resultados se etiquetan con la versión, el digest en ejecución y los `typeVersion`; un cambio de cualquiera de ellos los invalida hasta repetir M-01 y M-02. n8n no se actualiza sin una necesidad demostrada y una autorización expresa.

**Criterios de cierre de F3a, F3b y de preparación para producción.** Son tres criterios distintos y ninguno implica los otros:
- **F3a** se da por cerrada cuando este documento define el contrato de integración, los adaptadores, el flujo de nodos, los escenarios de error, los criterios de aceptación y la Definition of Done, cada decisión de «Estado de las decisiones de F3a» figura como definida o como explícitamente pendiente con su efecto, y el README de `automation/` registra la evidencia informada sin afirmar que exista el workflow ni dar por superada ninguna prueba de F3b; las sondas preparatorias M-01 y M-02 se registran como tales. La aprobación y el cierre documental de F3a dependen de la revisión de este documento y de que el README registre con precisión la evidencia y sus límites. Las decisiones pendientes no impiden por sí solas aprobar F3a como fase documental: F3a-P3 bloquea el cierre de F3b y la preparación para producción; F3a-P6 debe quedar decidida y documentada antes de declarar F3b cerrada; y F3a-P7, F3a-P8 y F3a-P9 también bloquean la preparación para producción.
- **F3b** se da por cerrada cuando F3a-P1, F3a-P2, F3a-P3 y F3a-P6 están decididas y documentadas en este documento (F3a-P3 bloquea el cierre; F3a-P2 y F3a-P6 se documentan con la evidencia correspondiente antes de declarar F3b cerrada), M-10 demuestra R-END con el mecanismo decidido, la exportación de WF2 cumple el contrato completo y está versionada sin credenciales, las pruebas `M-01` a `M-24` de «Integración con n8n (fase F3b)» (sección 14) se han ejecutado con la identidad del entorno registrada y su resultado real está en el README, y cada punto de «Verificación pendiente de WF2 en n8n» figura como verificado o como pendiente con su motivo. Cerrar F3b no cumple por sí sola la Definition of Done de WF2.
- **Preparación para producción** exige que F3a-P3 esté decidida y que el mecanismo preventivo de R-END decidido esté implementado y validado mediante `M-10`. Exige además las pruebas `P-01` a `P-04`: la solución de exclusión entre ejecuciones decidida, implementada y probada («Concurrencia de ejecuciones de WF2»), la decisión sobre el límite de espera de bloqueo del `PATCH` de riesgo («Errores de FastAPI en WF2»), la vigilancia de R-END y la conservación de ejecuciones verificada («Registro de ejecuciones de n8n y conservación»). Hasta entonces WF2 no se activa en la instancia real ni en una compartida.

**Restricciones de F3a.** F3a es una fase documental. La fuente normativa única de F3a es este documento. `automation/README.md` registra evidencia, estado y resultados de validación; no constituye una fuente contractual independiente. La entrega incluye además los seis artefactos auxiliares de investigación de `automation/investigacion-runindex/`, que permiten reproducir la matriz sintética de `$node["resumen"].runIndex`; no son implementación de WF2, adaptadores ni workflows. Las dependencias declaradas en el `package.json` de ese directorio pertenecen exclusivamente al arnés de investigación y se instalan en una carpeta temporal: no se incorporan al runtime ni a las dependencias de ejecución de CargoFlow.

F3a no modifica `wf2-logic.js` ni sus pruebas históricas, FastAPI, PostgreSQL ni ningún contrato de API; no crea, importa ni activa ningún workflow; no cambia la instancia de n8n ni su versión; no añade dependencias al runtime de CargoFlow ni resuelve las decisiones pendientes de «Estado de las decisiones de F3a». Los datos de este documento no incluyen valores de credenciales.

### Fase F3b de WF2: implementación del workflow y validación real en n8n

F3b es la fase posterior a F3a. Implementa el workflow de WF2 conforme a «Fase F3a de WF2: contrato de integración con n8n» y lo valida en una instancia real y desechable de n8n. M-01 quedó superada el 2026-12-29. M-02 cuenta con evidencia ampliada de 64 ejecuciones HTTP, 65 invocaciones de Code y 4 escenarios bloqueados, pero sigue incompleta por las limitaciones de registro y conservación descritas en el README de `automation/`. La implementación del workflow, los adaptadores y la exportación final de WF2 siguen pendientes. Esta subsección fija el alcance de F3b y no da por hecho nada más de lo que describe.

**Alcance de F3b.**
1. La exportación JSON de WF2, versionada en `automation/` sin credenciales («Exportaciones de workflows y configuración inicial de n8n»), que cumple el flujo, la configuración de los nodos HTTP Request y los contratos de F3a.
2. El archivo `automation/wf2/wf2-n8n-adapters.js` (F3a-P1) y la composición de sus adaptadores con los fragmentos («Composición del código de los nodos Code»), y sus pruebas con datos de entrada capturados en la versión fijada.
3. La instancia desechable de integración, con la versión y la imagen fijadas («Identidad del entorno de n8n»).
4. Las pruebas `M-01` a `M-24` de «Integración con n8n (fase F3b)» (sección 14), ejecutadas, con su resultado real registrado en el README.
5. La resolución, con esa evidencia, de las decisiones de F3a que dependen de ella (F3a-P3 y F3a-P6; F3a-P2 ya está decidida).

**Pruebas nuevas sin n8n.** Las pruebas nuevas de adaptación y composición que se automaticen sin una instancia de n8n van en `automation/wf2/tests-n8n/` (F3a-P5). Las pruebas históricas de F2b permanecen exclusivamente en `automation/wf2/tests/`, con su huella y sus 811 pruebas intactas. La carpeta nueva aloja:
- las pruebas de los adaptadores;
- la composición y las comprobaciones V-1 a V-5 que se puedan automatizar;
- las pruebas complementarias de `no_reconocido`.

Esta batería tiene su propio comando de ejecución y su propio registro de resultados en `automation/README.md`. Puede reutilizar `automation/wf2/tests/harness.js`, sin modificarlo, cuando corresponda. No sustituye las pruebas `M-01` a `M-24` en n8n. La carpeta y sus archivos se crean en F3b y todavía no existen.

**Condiciones de inicio.** F3a aprobada. La primera prueba de F3b es M-01.

**Fuera de F3b.**
- La solución de exclusión entre ejecuciones y las pruebas `P-01` a `P-04` («Concurrencia de ejecuciones de WF2»).
- El límite de espera de bloqueo de `PATCH /api/shipments/{id}/risk`, que requiere documentarlo antes en las secciones 6 y 7.
- La deduplicación de `risk_alert`, WF1 y WF3.
- Cualquier cambio de FastAPI, PostgreSQL o de la versión de n8n.

**Restricciones.** F3b no usa la instancia real ni datos productivos, no añade credenciales a la exportación, no registra como cumplida ninguna prueba que no se haya ejecutado, y una respuesta generada por un servidor auxiliar o por el proxy de inyección de fallos nunca se registra como generada por FastAPI. No modifica `wf2-logic.js`: el código de adaptación va en `wf2-n8n-adapters.js` (F3a-P1).

**Registro de resultados.** El README de `automation/` registra el resultado real de cada prueba, no el esperado: la identidad del entorno, el comando o el procedimiento, la fecha y la evidencia, con los datos de prueba saneados. Declara qué sigue pendiente.

**Criterio de cierre.** El de F3b en «Criterios de cierre de F3a, F3b y de preparación para producción».

### Prototipo parcial de WF2

En una comprobación anterior de la instancia de n8n se informó la versión 2.34.4; ese dato es histórico y no prueba la versión actual («Exportaciones de workflows y configuración inicial de n8n»). Una primera comprobación informó cero workflows procesados; ese resultado no permitía determinar cuántos workflows estaban configurados o activos. Una comprobación posterior encontró en la instancia un prototipo parcial de WF2 con dos nodos: un Schedule Trigger configurado cada 15 minutos y un HTTP Request que envía un `PATCH` con una credencial Header Auth y el cuerpo `delay_risk_score: 0.75` a un Shipment concreto. Es el resultado de aquella comprobación: su existencia actual en la instancia no se ha verificado.

**Evidencia de la ejecución manual.** La ejecución manual terminó correctamente. FastAPI respondió con el Shipment actualizado y una consulta `GET` posterior devolvió `delay_risk_score: 0.75`, de modo que la persistencia queda confirmada a través de la API. Esa es toda la evidencia obtenida. No se observó ninguna ejecución disparada por el Schedule Trigger ni ningún evento `risk_alert` (con un score superior a 0.7, FastAPI intenta publicarlo tras el commit, de forma best-effort, sección 8; ese intento no se ha verificado), no hay una exportación versionada del prototipo y no se ha registrado si el workflow está publicado o activado.

**El prototipo no satisface el contrato completo de WF2.** Solo ejercita `PATCH /api/shipments/{id}/risk` con un valor constante sobre un Shipment fijo. Con esos dos nodos no consulta `GET /api/shipments?status=in_transit` ni valida la lista, no calcula `delay_risk_score` con la fórmula de la sección 6 (0.75 es un valor fijo, no un resultado), no captura el instante de referencia, no aplica «Datos válidos para el cálculo de WF2» ni la política de «Errores de FastAPI en WF2», y no comprueba que la respuesta del `PATCH` devuelva el mismo `id` y un `delay_risk_score` igual al enviado. WF2 completo no está implementado ni exportado. La lógica aislada se probó después, en F2b; siguen pendientes las pruebas de integración de WF2 y la comprobación de la interpretación UTC en n8n (sección 14). Este prototipo no sustituye ninguna de ellas.

Todo workflow que se presente como prototipo de WF2 (en una instancia o en una copia), incluido este, no es el WF2 de esta sección y no se declara, exporta ni versiona como WF2. Se mantiene separado del WF2 final.

**Auditoría.** El prototipo se audita contra este documento antes de decidir si se completa o se reemplaza. El resultado, con el estado de cada criterio (cumple, cumple en parte o no cumple) y las diferencias encontradas, se registra en el README de `automation/`, que contiene la auditoría del prototipo descrito arriba. Criterios:

| Criterio | Fuente |
|---|---|
| Disparo con Cron cada 15 minutos | Sección 9 (WF2) |
| Consulta `GET /api/shipments?status=in_transit` con `X-N8N-API-Key` | Secciones 9 y 10.2 |
| Calcula `delay_risk_score` con la fórmula del MVP | Sección 6 |
| Persiste con `PATCH /api/shipments/{id}/risk` y un body válido | Sección 7 |
| n8n no accede directamente a PostgreSQL ni publica eventos directamente: `risk_alert` lo publica FastAPI | Secciones 4, 8 y 9 |
| Usa únicamente las rutas autorizadas a la identidad de servicio | Sección 10.2 |
| Las credenciales están en el sistema de credenciales de n8n y no en nodos ni parámetros | Sección 10.3 |

**Resultado.** Tras la auditoría, ese prototipo se completa o se reemplaza; la auditoría registrada en el README confirma que no cumple el contrato completo y la decisión entre ambas opciones está pendiente. La exportación de WF2 se versiona solo cuando el workflow cumple el contrato completo de esta sección y supera la comprobación de credenciales de «Exportaciones de workflows y configuración inicial de n8n». Mientras tanto, un prototipo no cuenta como WF2 en la Definition of Done. Si se conserva una copia del prototipo para la auditoría, se identifica expresamente como prototipo, no ocupa el lugar de la exportación de WF2 y cumple las mismas reglas sobre credenciales.

### Exportaciones de workflows y configuración inicial de n8n

Los workflows finales se versionan como exportaciones JSON de n8n en el directorio `automation/` del repositorio, una por workflow (WF1 y WF2). Un prototipo parcial de WF2 no se exporta como WF2 («Prototipo parcial de WF2») y WF3 no se exporta ni se importa mientras permanezca inactivo («WF3 — Reporte diario»). La exportación es la referencia versionada de cada workflow: todo cambio hecho en n8n se vuelve a exportar y se versiona.

Las exportaciones no contienen secretos ni valores de credenciales. Las credenciales se almacenan en el sistema de credenciales de n8n (sección 10.3) y las exportaciones solo las referencian. Antes de versionar una exportación se comprueba que ningún nodo, cabecera ni parámetro contiene el valor de `N8N_WEBHOOK_SECRET` ni el de `N8N_API_KEY`.

**Versión de n8n.** La imagen de n8n se fija a una versión exacta, nunca a una etiqueta flotante (`latest` o sin etiqueta). Antes de fijarla se comprueba la versión real de la instancia existente mediante evidencia de su pantalla Settings/About o de la CLI de n8n: ni este documento ni el README histórico prueban la versión actual. La versión fijada y su evidencia se registran en el README, junto con la identidad de la imagen y de los nodos («Identidad del entorno de n8n» en «Fase F3a de WF2: contrato de integración con n8n»). Modificar el `docker-compose.yml` de la instancia existente es un cambio aparte.

**Instancia desechable de integración de WF2.** Las pruebas de integración usan una instancia de n8n aparte, con la versión fijada, nunca la instancia existente ni sus datos. Se configura con `GENERIC_TIMEZONE=America/New_York` y con la zona del propio workflow también en `America/New_York` (distinta de UTC, sección 14), y con `N8N_CONCURRENCY_PRODUCTION_LIMIT=1` («Concurrencia de ejecuciones de WF2»), que es el mecanismo de integración y no la solución para producción. Se verifica la zona local efectiva del proceso Node.js de n8n y, si hace falta, se fija `TZ=America/New_York`. La lógica de WF2 no depende de la zona de la instancia: además se prueba con las zonas `UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo` (sección 14).

**Proxy de inyección de fallos.** Para provocar los códigos HTTP y los fallos de comunicación que FastAPI real no reproduce de forma determinista, las pruebas de integración pueden interponer un proxy de inyección de fallos entre n8n y FastAPI. Se usa exclusivamente en esas pruebas desechables: nunca en la instancia real y nunca con datos productivos.

La configuración inicial es manual:

1. Definir `N8N_WEBHOOK_SECRET` y `N8N_API_KEY` en `.env`, con valores distintos entre sí (sección 10.3). Sin `N8N_WEBHOOK_SECRET`, FastAPI no envía el aviso.
2. Definir `N8N_WEBHOOK_URL` según dónde corra FastAPI (tabla siguiente).
3. Crear en n8n una credencial Header Auth para el nodo Webhook de WF1, con la cabecera `X-Webhook-Secret` y el valor de `N8N_WEBHOOK_SECRET`.
4. Crear en n8n una credencial Header Auth para las llamadas a FastAPI, con la cabecera `X-N8N-API-Key` y el valor de `N8N_API_KEY`.
5. Importar las exportaciones finales de WF1 y WF2 y comprobar que cada nodo usa la credencial que le corresponde.
6. Comprobar que la URL base de FastAPI que usan los workflows es la de la sección 11.
7. Configurar y verificar la conservación de ejecuciones («Registro de ejecuciones de n8n y conservación»).
8. Activar WF1 y WF2.
9. Comprobar el Webhook de WF1 extremo a extremo («Verificación pendiente en n8n») y registrar en el README la versión de n8n instalada y el resultado.

| Dónde corre FastAPI | `N8N_WEBHOOK_URL` |
|---|---|
| Dentro de `docker compose` | `http://n8n:5678/webhook` |
| Directamente en el host | `http://localhost:5678/webhook` |

Dentro de `docker compose`, el contenedor del backend debe recibir `N8N_WEBHOOK_URL=http://n8n:5678/webhook` sin depender del valor del `.env` pensado para ejecutar FastAPI en el host: `localhost` dentro del contenedor apunta al propio backend y no alcanza a n8n (sección 11). El mecanismo (por ejemplo, la clave `environment` de `docker-compose.yml`) y el resto de este procedimiento se documentan en el README. Ni este documento ni el repositorio contienen ni generan valores de credenciales.

### Registro de ejecuciones de n8n y conservación

El registro de ejecuciones de n8n es un registro operativo: sirve para diagnosticar y revisar lo que hicieron WF1 y WF2, pero no es una auditoría persistente. n8n conserva las ejecuciones según su configuración y puede eliminarlas por antigüedad o por cantidad, y su contenido no sustituye al estado persistente: este vive en el Shipment en PostgreSQL (`assigned_at` indica cuándo se asignó, no quién ni con qué resultado). El MVP no tiene una auditoría persistente de asignaciones; si se necesita, se define aquí antes de implementarse y no se resuelve ampliando la retención de n8n.

**Conservación de ejecuciones (requisito operativo).** La instancia de n8n se configura de forma explícita para:

- guardar los datos de las ejecuciones de WF1 y WF2, tanto las correctas como las fallidas;
- conservarlas durante un período y hasta una cantidad máxima definidos por el operador y escritos en el README (este documento no fija los valores);
- no depender de los valores por defecto de n8n.

**Verificación.** Al configurar la instancia, y cada vez que cambie su configuración, se comprueba en la propia instancia que: una ejecución de WF1 muestra los datos de entrada y de salida de cada nodo; las ejecuciones fallidas se conservan; y la conservación configurada coincide con la escrita en el README. Si la conservación configurada es menor que la necesaria para la revisión operativa, el requisito no se da por cumplido.

---

## 10. Seguridad (nivel MVP, pero real)

### 10.1 Autenticación
- Los usuarios humanos se autentican mediante JWT firmado con HS256 y expiración corta.
- El JWT se envía en la cabecera `Authorization` con la forma `Bearer <JWT>`. El nombre del esquema no distingue mayúsculas de minúsculas (`Bearer` y `bearer` son equivalentes). Un esquema distinto de `Bearer`, o un valor sin token tras el esquema, es una credencial inválida (sección 10.4).
- El claim `sub` del JWT es el `User.id` del usuario humano, escrito como un string en formato UUID canónico `8-4-4-4-12`; los dígitos hexadecimales se aceptan en mayúsculas y en minúsculas. Un `sub` ausente, vacío, que no sea un string o con cualquier otra forma (llaves, prefijo `urn:uuid:`, sin guiones, espacios) es una credencial inválida (sección 10.4).
- Las contraseñas se almacenan mediante bcrypt, nunca en texto plano.
- El refresh token queda pendiente de implementación; no se considera una funcionalidad ya disponible.
- n8n se autentica ante FastAPI mediante una API key independiente, enviada en la cabecera `X-N8N-API-Key`.
- La API key se configura mediante `N8N_API_KEY` en `.env`. Su valor nunca se escribe en este documento ni en archivos versionados.
- La identidad de servicio de n8n es independiente de los usuarios humanos. No se utilizará un usuario ficticio ni se aceptará la API key como si fuera un JWT.

### 10.2 Autorización por identidad y operación

**Admin**
- Puede consultar pedidos, envíos, conductores y vehículos.
- Puede crear y cancelar pedidos.
- Puede consultar detalles, asignar envíos y actualizar los estados de los envíos.
- Puede modificar el estado de los vehículos.
- Puede consultar el reporte diario (`GET /api/reports/daily`) cuando la ruta esté implementada (sección 3).
- Es la única identidad con acceso a `GET /api/orders`, `POST /api/orders`, `GET /api/orders/{id}`, `PATCH /api/orders/{id}/status`, `GET /api/vehicles`, `PATCH /api/vehicles/{id}/status` y `GET /api/drivers`; cualquier otra identidad recibe 401 o 403 según la sección 10.4.
- No puede actualizar directamente el riesgo de retraso mediante el endpoint reservado a n8n.

**Driver**
- Solo puede consultar los envíos que le pertenecen.
- Solo puede consultar el detalle de sus propios envíos. El detalle (`GET /api/shipments/{id}`) de un envío ajeno o inexistente responde 403: la propiedad se comprueba antes de la existencia y el 404 solo lo ve un admin, igual que en la ruta del conductor (`GET /api/drivers/{id}/shipments`).
- Puede actualizar el estado de sus propios envíos (`PATCH /api/shipments/{id}/status`), respetando las transiciones válidas del ciclo de vida. Un envío ajeno, inexistente o sin conductor asignado, o un usuario driver sin Driver asociado, responde 403: la propiedad se comprueba antes de la existencia y el 404 solo lo ve un admin, igual que en el detalle y en la ruta del conductor.
- No puede consultar pedidos (`GET /api/orders` y `GET /api/orders/{id}` responden 403), crear ni cancelar pedidos (`POST /api/orders` y `PATCH /api/orders/{id}/status` responden 403), listar vehículos ni conductores (`GET /api/vehicles` y `GET /api/drivers` responden 403), cambiar el estado de un vehículo (`PATCH /api/vehicles/{id}/status` responde 403), consultar envíos globales (`GET /api/shipments`, con o sin `status`, responde 403), asignar envíos (`POST /api/shipments/{id}/assign` responde 403), modificar riesgos ni administrar conductores o vehículos.

**n8n (identidad de servicio)**

La identidad de servicio puede usar exclusivamente estas cuatro operaciones y no amplía permisos sobre ninguna otra ruta:

| Operación | Permiso | Usada por |
|---|---|---|
| `GET /api/shipments?status=pending` | Sí | WF1 (Cron) |
| `GET /api/shipments?status=in_transit` | Sí | WF2 |
| `POST /api/shipments/{id}/assign` | Sí | WF1 |
| `PATCH /api/shipments/{id}/risk` | Sí (reservada a n8n) | WF2 |

- `GET /api/shipments` con la identidad de servicio, sin `status` o con `status=assigned`, `status=delivered` o `status=cancelled`, responde 403. Un `status` inválido o repetido (sección 7) responde 422 y no 403: el 403 corresponde solo a la ausencia del parámetro o a un estado válido que el servicio no puede consultar.
- En cualquier otra ruta la credencial de servicio no concede acceso: se ignora y la petición se trata como si no la incluyera (sección 10.4).
- No puede cancelar pedidos, modificar estados de envíos, consultar pedidos, conductores ni vehículos, administrar usuarios, conductores o vehículos ni acceder a otras operaciones.

**Matriz de autorización por operación**

Cada operación de la sección 7 admite únicamente las identidades marcadas en su fila: una identidad no marcada no tiene acceso. «Público» significa que la operación no exige credencial.

- **Sí**: la identidad puede ejecutar la operación.
- **Propios**: solo sobre los recursos que le pertenecen (sección 10.4); un recurso ajeno o inexistente, o un usuario driver sin Driver asociado, responde 403.
- **No**: sin permiso. Una identidad humana válida recibe 403. La identidad de servicio, en una ruta humana, no cuenta como identidad: su API key se ignora y la respuesta es 401 (sección 10.4).
- **Por definir**: la autorización de esa identidad todavía no está decidida; mientras no se documente, no se le concede acceso por defecto (sección 10.4).
- **—**: no aplica, porque la operación es pública.

| Operación | Público | admin | driver | Identidad de servicio |
|---|---|---|---|---|
| `POST /api/auth/login` | Sí | — | — | — |
| `GET /health` | Sí | — | — | — |
| `GET /api/auth/me` | No | Sí | Sí | No |
| `GET /api/orders` | No | Sí | No | No |
| `POST /api/orders` | No | Sí | No | No |
| `GET /api/orders/{id}` | No | Sí | No | No |
| `PATCH /api/orders/{id}/status` | No | Sí | No | No |
| `GET /api/shipments` | No | Sí | No | Solo `status=pending` o `status=in_transit` |
| `GET /api/shipments/{id}` | No | Sí | Propios | No |
| `POST /api/shipments/{id}/assign` | No | Sí | No | Sí |
| `PATCH /api/shipments/{id}/status` | No | Sí | Propios | No |
| `PATCH /api/shipments/{id}/risk` | No | No | No | Sí |
| `GET /api/vehicles` | No | Sí | No | No |
| `PATCH /api/vehicles/{id}/status` | No | Sí | No | No |
| `GET /api/drivers` | No | Sí | No | No |
| `GET /api/drivers/{id}/shipments` | No | Sí | Propios | No |
| `GET /api/reports/daily` | No | Sí | Por definir | No |

- `GET /health` es un endpoint público de infraestructura (liveness, sección 7): no exige credencial, por lo que sus tres columnas de identidad no aplican (`—`). No es una operación de servicio ni una quinta operación de la identidad de servicio.
- `GET /api/reports/daily` no está implementada: su fila fija desde ahora que el admin tiene permiso (sección 3), que el del driver queda por definir y que la identidad de servicio no tiene permiso. Esta matriz no amplía la identidad de servicio ni añade una quinta operación: WF3 (sección 9) no puede activarse hasta que se documente una forma autorizada de consultar esta ruta.
- La política de una ruta nueva (sus identidades permitidas) se registra en la sección 7 y en esta matriz antes de implementarla.

### 10.3 Protección de credenciales y comunicaciones
- Las variables sensibles se almacenan en `.env`, nunca se versionan. `.env.example` sí se incluye en el repositorio, sin secretos reales.
- `N8N_WEBHOOK_SECRET` protege la comunicación FastAPI → n8n mediante `X-Webhook-Secret` (sección 9).
- `N8N_API_KEY` protege la comunicación n8n → FastAPI mediante `X-N8N-API-Key`.
- Ambos secretos son independientes y no deben intercambiarse.
- Las credenciales de n8n se almacenan en su sistema de credenciales, no directamente en el código de los workflows ni en sus exportaciones versionadas (sección 9).
- La API key de servicio debe poder rotarse sin modificar la lógica de negocio.
- Las comparaciones de secretos deben realizarse de forma segura.

### 10.4 Reglas de autorización
- Cada endpoint comprueba explícitamente qué identidades pueden utilizarlo.
- La autenticación y la autorización son responsabilidades separadas.
- Una credencial ausente o inválida produce HTTP 401.
- Una identidad válida sin permiso para la operación produce HTTP 403.
- Las consultas y modificaciones de drivers deben comprobar la propiedad del recurso (`GET /api/shipments/{id}`, `PATCH /api/shipments/{id}/status` y `GET /api/drivers/{id}/shipments`).
- Las rutas restringidas a admin (sección 10.2) comprueban el rol antes que la existencia del recurso: un usuario que no es admin recibe 403 exista o no el recurso, y el 404 solo lo ve un admin.
- El acceso se concede por lista de permitidos: cada operación admite únicamente las identidades que la matriz de la sección 10.2 marca para ella, y un rol no listado no recibe acceso por defecto ni hereda los permisos de admin, de driver ni de la identidad de servicio. Un usuario autenticado cuyo rol no es `admin` ni `driver` (hoy el único enum de roles, sección 6, o un rol que se añada sin actualizar este documento) recibe 403 en toda ruta protegida de la matriz, sin excepción: `GET /api/auth/me`, `GET /api/drivers/{id}/shipments`, `PATCH /api/shipments/{id}/status` y todas las demás. Exigir un JWT válido no basta para dar por cumplida la regla: cada ruta comprueba el rol de forma explícita, y una ruta que solo excluye al rol `driver` o solo comprueba la propiedad cuando el usuario es `driver` no la cumple, porque dejaría a un rol desconocido con los permisos de admin.
- Los endpoints de n8n solo aceptan la identidad de servicio en las operaciones expresamente autorizadas.
- La autenticación humana no debe otorgar automáticamente permisos de servicio, ni viceversa.

**Doble autenticación y precedencia de errores**

Hay tres clases de ruta: *humanas* (todas salvo las cuatro operaciones de servicio), *dobles* (`POST /api/shipments/{id}/assign` y `GET /api/shipments`: admin o identidad de servicio) y *de servicio* (`PATCH /api/shipments/{id}/risk`: solo la identidad de servicio). Reglas:

- Una petición se evalúa con una sola identidad. En las rutas dobles y de servicio, recibir a la vez la cabecera `Authorization` y la cabecera `X-N8N-API-Key` es una petición ambigua: se rechaza con 401 sin evaluar ninguna de las dos.
- Una cabecera presente cuenta como credencial presentada aunque su valor esté vacío o, en `Authorization`, no tenga la forma `Bearer <JWT>` de la sección 10.1 (esquema distinto o sin token): se evalúa como credencial inválida y no como ausente, y recorre la precedencia de más abajo igual que cualquier otra credencial presentada. Solo la ausencia de la cabecera equivale a «sin credenciales». La ambigüedad de la regla anterior depende de la presencia de ambas cabeceras, no de su validez ni de que su valor esté vacío.
- En las rutas humanas la API key se ignora siempre: no se valida y no cambia el resultado, tampoco cuando la cabecera está presente con valor vacío.
- Sin ninguna credencial la respuesta es 401, también cuando el servidor no tiene `N8N_API_KEY` configurada: no se revela la configuración a quien no presenta una clave.
- Si en una ruta doble o de servicio llega solo `X-N8N-API-Key` y el servidor no tiene `N8N_API_KEY` configurada (vacía o solo espacios), la identidad de servicio está deshabilitada y la respuesta es 503 (falla cerrada). La falta de configuración no afecta a los usuarios humanos.
- Un JWT válido en la ruta de servicio es una identidad humana sin permiso: 403.

| Petición | Ruta humana | Ruta doble | Ruta de servicio |
|---|---|---|---|
| Sin credenciales | 401 | 401 | 401 |
| Solo JWT válido con permiso | continúa | continúa | — (ningún rol tiene permiso) |
| Solo JWT válido sin permiso (rol o propiedad) | 403 | 403 | 403 |
| Solo JWT inválido o expirado | 401 | 401 | 401 |
| Solo API key válida, operación permitida al servicio | 401 (API key ignorada) | continúa | continúa |
| Solo API key válida, operación no permitida al servicio | 401 (API key ignorada) | 403 | — |
| Solo API key inválida | 401 (API key ignorada) | 401 | 401 |
| Solo API key y servidor sin `N8N_API_KEY` configurada | 401 (API key ignorada) | 503 | 503 |
| JWT y API key a la vez | se evalúa solo el JWT: continúa, 401 o 403 | 401 (ambigua) | 401 (ambigua) |

Orden de precedencia (se aplica el primer caso que corresponda):

1. Credenciales ambiguas (rutas dobles y de servicio): 401.
2. Identidad de servicio deshabilitada (solo API key, sin `N8N_API_KEY` configurada): 503.
3. Credencial ausente o inválida: 401.
4. Identidad válida sin permiso (rol, propiedad del recurso u operación no permitida al servicio): 403.
5. Recurso inexistente: 404. Para un driver, la propiedad se comprueba antes de la existencia (403 exista o no el recurso).
6. Reglas de negocio de la operación: 400 o 409.

El orden de 422 (formato inválido de ruta, query o cuerpo) respecto de 401 y 403 no forma parte de este contrato: FastAPI puede rechazar un cuerpo JSON malformado antes de ejecutar la autenticación. Las pruebas de aceptación no deben depender de ese orden. La única excepción es el 422 de `status` de `GET /api/shipments` (sección 7) con un admin o una identidad de servicio autenticados: ahí está fijado, porque ningún 401, 403 ni 503 compite con él; con credencial ausente, inválida o ambigua, o con la identidad de servicio deshabilitada, su orden frente al 401 o al 503 resultante no forma parte de este contrato.

### 10.5 CORS y configuración
- CORS se configura explícitamente para los orígenes conocidos; nunca se utiliza `*` en producción.
- Los secretos reales no se almacenan en el repositorio, logs ni respuestas HTTP.

---

## 11. Docker

```
docker-compose.yml
├── frontend        (React, puerto 3000)
├── backend         (FastAPI, puerto 8000)
├── postgres        (puerto 5432)
├── redis           (puerto 6379)
├── notifications   (Node.js, puerto 4000)
└── n8n             (puerto 5678)
```

Objetivo: `docker compose up --build` levanta los servicios de la lista. No equivale a una automatización completa: la configuración inicial de n8n (credenciales, importación y activación de WF1 y WF2; sección 9) es manual y se documenta en el README.

Dentro de `docker compose`, el backend alcanza a n8n por el nombre del servicio: `N8N_WEBHOOK_URL=http://n8n:5678/webhook`. `localhost` dentro del contenedor del backend apunta al propio backend, no a n8n. `http://localhost:5678/webhook` solo es válido cuando el backend se ejecuta directamente en el host, donde n8n publica el puerto 5678.

En sentido inverso, dentro de `docker compose` n8n alcanza a FastAPI por el nombre del servicio: `http://backend:8000`. `localhost` dentro del contenedor de n8n apunta a n8n, no a FastAPI.

---

## 12. Estrategia de Git
- Ramas: `main`, `develop`, `feature/<nombre>`
- Commits convencionales: `feat:`, `fix:`, `docs:`, `chore:`
- Pull requests incluso trabajando solo — demuestra proceso, no solo código.

---

## 13. Plan de sprints

| Sprint | Contenido |
|---|---|
| 0 | Este documento, repo, esqueleto de Docker, esquema de BD |
| 1 | Backend: auth + CRUD de orders/shipments/vehicles/drivers |
| 2 | Frontend: dashboard consumiendo el backend real |
| 3 | Flutter: login + ruta del día + actualizar estado |
| 4 | Node.js (WebSocket) + n8n (WF1 y WF2) |
| 5 | Tests, README, demo de 3 minutos |

La duración de cada sprint depende de las horas por semana disponibles — no hay una fecha fija todavía.

---

## 14. Definition of Done
- Cada endpoint de la sección 7 tiene al menos un test.
- El aviso de pedido creado (sección 9) debe tener pruebas de: su payload; la cabecera `X-Webhook-Secret`; que se ejecuta después del commit; la ausencia de `N8N_WEBHOOK_URL` o de `N8N_WEBHOOK_SECRET` (no se intenta enviar), y que un valor compuesto únicamente por espacios en blanco en cualquiera de las dos tampoco provoca el envío; una respuesta HTTP no 2xx; y un timeout o error de comunicación. En los casos de fallo, el `201` de `POST /api/orders` no se ve afectado.
- Las rutas con identidad de servicio (`GET /api/shipments`, `POST /api/shipments/{id}/assign` y `PATCH /api/shipments/{id}/risk`) tienen una prueba por cada fila de la matriz de la sección 10.4 que les corresponde, incluidos credencial ausente, inválida, ambigua (JWT y API key a la vez) y `N8N_API_KEY` sin configurar (503). Una ruta humana representativa prueba que la API key se ignora, con y sin JWT. `GET /api/shipments` con la identidad de servicio, sin `status` o con `assigned`, `delivered` o `cancelled`, responde 403. `POST /api/shipments/{id}/assign` la ejecuta un admin y un usuario driver recibe 403. Ninguna prueba depende del orden de 422 respecto de 401 o 403.
- El parámetro `status` de `GET /api/shipments` (sección 7) tiene pruebas, con un admin y con la identidad de servicio autenticados, de que responde 422 ante un valor desconocido, vacío, con mayúsculas o con espacios y ante un `status` repetido (con el mismo valor, con valores distintos o con todos válidos), sin depender de qué valor conserve el framework; y de que la identidad de servicio con un estado válido pero no autorizado sigue recibiendo 403. Ninguna prueba fija el orden de ese 422 respecto de un 401 o un 503.
- El formato de la credencial (secciones 10.1 y 10.4) tiene pruebas de: `Authorization: Bearer <JWT>` válido, también con el esquema en minúsculas; un esquema distinto de `Bearer`, `Bearer` sin token y una cabecera `Authorization` vacía tratados como credencial inválida (401) y no como ausente; ambas cabeceras presentes, aunque una esté vacía, rechazadas con 401 por ambigüedad; y una `X-N8N-API-Key` vacía, que nunca autentica, tampoco con `N8N_API_KEY` vacía (503).
- Un usuario driver solo puede consultar sus propios envíos y no puede listar envíos globales, con pruebas de: `GET /api/shipments`, con y sin `status`, responde 403; `GET /api/shipments/{id}` de un envío propio responde 200, y de un envío de otro conductor o inexistente responde 403; `GET /api/drivers/{id}/shipments` del propio conductor responde 200 solo con sus envíos, y de otro conductor, exista o no, responde 403; un usuario driver sin Driver asociado no puede consultar ningún envío (403); y ninguna respuesta a un driver contiene envíos de otro conductor.
- Las rutas restringidas a admin (`GET /api/orders`, `POST /api/orders`, `GET /api/orders/{id}`, `PATCH /api/orders/{id}/status`, `GET /api/vehicles`, `PATCH /api/vehicles/{id}/status` y `GET /api/drivers`, sección 10.2) tienen pruebas de: un admin obtiene el resultado ya definido para la operación; un usuario driver, con y sin Driver asociado, recibe 403, también con un `{id}` inexistente en las rutas con `{id}`; una credencial ausente o inválida da 401; la API key de servicio sola da 401 y, junto a un JWT, solo se evalúa el JWT; y un 403 no tiene efectos (en `POST /api/orders` no se crea ningún pedido ni Shipment, no se toma el punto de serialización y no se programa el aviso a n8n; en `PATCH /api/orders/{id}/status` no se cancela nada, no se liberan recursos y no se publica ningún evento; en `PATCH /api/vehicles/{id}/status` no se modifica el vehículo).
- `PATCH /api/shipments/{id}/status` (sección 7) tiene pruebas de: un admin actualiza cualquier envío existente y recibe 404 si no existe; un driver actualiza con una transición válida un envío propio (200); un envío de otro conductor, uno inexistente, un Shipment `pending` sin conductor y un usuario driver sin Driver asociado responden el mismo 403; un 403 no modifica el Shipment, el Order, el vehículo ni el conductor y no publica ningún evento; una transición no válida de un envío propio responde 400; y la API key de servicio sola da 401 y, junto a un JWT de un driver ajeno, 403.
- Un rol desconocido no obtiene acceso a ninguna ruta protegida (sección 10.4). Una prueba recorre todas las rutas protegidas implementadas de la matriz de la sección 10.2 con un usuario autenticado cuyo rol no es `admin` ni `driver` (la prueba simula el rol, porque el enum de la base de datos solo admite esos dos valores) y comprueba que cada una responde 403, también `GET /api/auth/me`, `GET /api/drivers/{id}/shipments` y `PATCH /api/shipments/{id}/status`, con un `{id}` existente y con uno inexistente en las rutas con `{id}`, y que ese 403 no modifica datos ni publica eventos. No se da una ruta por conforme porque exija un JWT.
- Cada endpoint protegido (el que exige alguna credencial) tiene una política explícita en la matriz de la sección 10.2, con sus identidades permitidas. Una prueba compara las rutas registradas en la aplicación con la matriz y falla si una ruta protegida no figura en ella, y comprueba que las operaciones de la sección 7 y las filas de la matriz son las mismas. La política de una ruta nueva se registra en la sección 7 y en la matriz antes de implementarla.
- La comprobación de que la API key se ignora, que la viñeta de las rutas con identidad de servicio exige en una ruta humana representativa, se extiende a todas las rutas humanas protegidas implementadas de la matriz: con la API key sola responden 401 (con una clave válida, inválida o vacía) y, junto a un JWT, se evalúa solo el JWT. La API key no sustituye al JWT en ninguna ruta humana.
- La identidad de servicio solo tiene permiso en las cuatro operaciones de la sección 10.2 (`GET /api/shipments?status=pending`, `GET /api/shipments?status=in_transit`, `POST /api/shipments/{id}/assign` y `PATCH /api/shipments/{id}/risk`). Una prueba recorre las rutas implementadas de la matriz con la API key válida sola y comprueba que solo esas cuatro operaciones la aceptan, que cualquier otra responde 401 (ruta humana) o 403 (`GET /api/shipments` sin `status` o con un estado distinto de `pending` e `in_transit`) y que no existe una quinta operación autorizada.
- `GET /api/shipments` tiene pruebas del orden `orders.created_at` ascendente con desempate por `shipments.id` ascendente, con valores de `created_at` explícitos y con y sin filtro `status`. Antes de implementarlo se verificó en cada base de datos que no hay pedidos con `created_at` nulo, con el recuento registrado (sección 7).
- La respuesta de `GET /api/shipments` (sección 7) tiene pruebas de: es `list[ShipmentListOut]` y cada elemento conserva los campos de `ShipmentOut` e incluye `assigned_at` (igual a `Shipment.assigned_at` y `null` en un Shipment `pending`) y `priority` (igual a `Order.priority` del Order relacionado); con `status=in_transit` cada elemento trae `id`, `assigned_at`, `estimated_delivery` y `priority`; con una fecha almacenada conocida, el valor devuelto, interpretado como UTC, es el almacenado, sin desplazamiento de zona, y el texto de cada fecha de la lista es igual al que devuelve `ShipmentOut` para el mismo valor; el orden y el filtro `?status=` no cambian; y la respuesta de `GET /api/shipments/{id}`, `PATCH /api/shipments/{id}/status` y `PATCH /api/shipments/{id}/risk` sigue siendo `ShipmentOut`, sin `priority` y sin los campos que `ShipmentListOut` añade.
- La serialización temporal UTC explícita (secciones 6 y 7) tiene pruebas unitarias y de integración HTTP contra los esquemas y rutas que devuelven fechas:
  - `OrderOut`: `POST /api/orders`, `GET /api/orders`, `GET /api/orders/{id}` y `PATCH /api/orders/{id}/status`.
  - `ShipmentOut`: `GET /api/shipments/{id}`, `PATCH /api/shipments/{id}/status` y `PATCH /api/shipments/{id}/risk`.
  - `ShipmentListOut`: `GET /api/shipments`.
  - `DriverRouteShipmentOut`: `GET /api/drivers/{id}/shipments`.
  - `UserOut`: prueba del esquema mientras no exista una ruta implementada que lo utilice; si se incorpora a una respuesta, se prueba también mediante HTTP.

  Las pruebas verifican: que un `datetime` naive representa UTC y se devuelve con `Z`; que un `datetime` aware con offset distinto de UTC se convierte al instante UTC equivalente; que los seis dígitos de microsegundos se conservan; que los valores nullable siguen siendo `null`; que dos representaciones del mismo instante producen el mismo instante UTC; y que ningún esquema devuelve fechas con formatos particulares. Se comprueba también que el JSON Schema de salida mantiene `format: date-time` y que no cambia la estructura de las respuestas. Al menos una prueba de persistencia y lectura contra PostgreSQL desechable verifica el recorrido PostgreSQL → ORM → FastAPI → HTTP con la representación UTC explícita.
- La convención temporal de las columnas `timestamp` (sección 6) tiene pruebas contra un PostgreSQL desechable de que cada columna que la aplicación escribe (`created_at`, `orders.created_at`, `assigned_at`, `estimated_delivery` y `actual_delivery`) se almacena como UTC sin zona: con la zona de la sesión de PostgreSQL en UTC y con ella en otra zona (por ejemplo `America/Bogota`), la lectura del valor con SQL directo da la misma fecha y hora UTC; un valor con zona distinta de UTC se convierte a UTC antes de guardarse; y un valor leído por la API, interpretado como UTC, coincide con el almacenado. Mientras estas pruebas no se hayan ejecutado, la convención no se da por implementada. Las pruebas en SQLite complementan, no sustituyen.
- La interpretación de fechas por los consumidores (sección 6, «Convención temporal de las columnas `timestamp`») se comprueba en React, Flutter y n8n, ejecutando la comprobación con la zona horaria local del entorno de ejecución distinta de UTC (por ejemplo `America/Bogota`): como caso de compatibilidad, un texto de fecha y hora heredado o procedente de una fuente externa y sin designador de zona se interpreta como UTC, no como hora local, y da el mismo instante que el mismo texto con designador UTC. En React, la comprobación cubre todo el código que interprete o muestre las fechas de `GET /api/shipments` y el `created_at` de `GET /api/orders`, y comprueba también que la presentación usa `America/Bogota` con la etiqueta «Hora Colombia» y produce el mismo resultado (texto y DOM) en las zonas de ejecución que cubre la matriz de pruebas (`UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo`); en Flutter, el de las fechas de `GET /api/drivers/{id}/shipments` (`assigned_at`, `estimated_delivery` y `actual_delivery`); en n8n, la lógica de WF2 (con la gramática de fechas de la sección 9), ejecutada en las zonas `UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo` y repetida en la instancia de n8n desechable con la zona de la instancia y la del workflow en `America/New_York`. Las tres comprobaciones aplican la misma convención de la sección 6. Ninguna se da por cumplida mientras no se haya ejecutado y su resultado esté registrado.
- Antes de dar por implantada la convención temporal (sección 6) se registra, para cada base de datos, el resultado de la verificación previa de datos existentes, con los recuentos informativos, las inconsistencias reales y las excepciones aceptadas por separado. Una inconsistencia real detiene la implantación; los recuentos y las excepciones aceptadas se registran y no la detienen. No se corrigen datos automáticamente.
- La respuesta 200 de `PATCH /api/shipments/{id}/risk` (sección 7) tiene pruebas de que el cuerpo devuelve el mismo `id` de la ruta y un `delay_risk_score` no nulo que coincide con el enviado, con tolerancia absoluta de 1e-9, para los valores 0.0, 0.1, 0.7 y 1.0, y de que el valor devuelto es el persistido, releído de la base de datos. Ninguna se da por cumplida mientras no se haya ejecutado y su resultado esté registrado.
- WF2 (sección 9) tiene pruebas en dos niveles que no se confunden, y ninguno se da por cumplido mientras no se haya ejecutado y su resultado esté registrado:
  - **Lógica aislada** (la lógica de validación y cálculo de WF2 ejecutada fuera de n8n y de FastAPI, con entradas y reloj fijos). La fórmula de la sección 6, con `estimated_delivery` igual a `assigned_at` más 4 horas (`tiempo_estimado` de 4 horas, calculado a partir de las dos fechas), da estos resultados (se comparan con tolerancia absoluta de 1e-9):

    | Tiempo transcurrido | `normal` | `high` | `critical` |
    |---|---|---|---|
    | 0 h | 0.0 | 0.0 | 0.2 |
    | 2 h | 0.4 | 0.4 | 0.6 |
    | 4 h | 0.8 | 0.8 | 1.0 |
    | 6 h | 1.0 | 1.0 | 1.0 |

    A las 6 horas las tres prioridades alcanzan 1.0 porque se aplica `min(1.0, …)`. Ningún score queda fuera de 0–1 y 0 y 1 son resultados válidos. Cada condición de «Datos válidos para el cálculo de WF2» se rechaza por separado (fecha nula, fecha no interpretable, `estimated_delivery` igual o anterior a `assigned_at`, `assigned_at` posterior al instante de referencia, `priority` nula o fuera del conjunto), y un `assigned_at` igual al instante de referencia se acepta. El instante de referencia se captura una vez por pasada y no cambia aunque el reloj avance durante ella. Un Shipment inválido se omite y los demás de la misma lista se procesan. Cada fila de las tablas de «Errores de FastAPI en WF2» se prueba con respuestas simuladas: la acción (omitir y continuar, o detener), el registro con el id y el código cuando existen, que tras detener no se envía ningún `PATCH` más, que no hay reintentos y que la lista completa se valida antes del primer `PATCH`. Para el 200 del `PATCH` se prueban, como error de contrato, un cuerpo que no es un objeto JSON, un `id` distinto del solicitado, un `delay_risk_score` ausente, nulo, de texto (`"0.8"`), booleano (`true` y `false`), objeto o lista, no finito (`NaN`, `Infinity` y `-Infinity`, si el analizador los acepta; si no, el cuerpo no es un objeto JSON), menor que 0 o mayor que 1 (por ejemplo `-0.1`, `1.1` y, habiendo enviado 1, `1.0000000005`) y uno que difiere del enviado en más de 1e-9; y, como éxito, un valor que difiere en 1e-9 o menos, los extremos 0 y 1, y un `id` con distinta capitalización. Además, la lógica aislada prueba:
    - **Tiempo estimado derivado.** Con `estimated_delivery` distinto de `assigned_at` más 4 horas (por ejemplo, 2 y 8 horas), `tiempo_estimado` es la diferencia real de las dos fechas y el score cambia en consecuencia; ninguna constante de 4 horas interviene.
    - **Microsegundos exactos.** Las fechas con fracción de uno a seis dígitos conservan sus microsegundos (`.1` y `.100000` son el mismo instante); una diferencia de un microsegundo entre `assigned_at` y el instante de referencia decide la condición 3; ningún valor se trunca a milisegundos; el instante de referencia es `Date.now()` multiplicado por 1000 y se captura una sola vez.
    - **Normalización.** El score pasa por la aritmética entera y el redondeo half-up a 15 decimales de la sección 6. En el caso de frontera de 3.5 horas con `normal` (matemáticamente 0.7) el decimal normalizado es `0.700000000000000` (comparación del texto del decimal, no de coma flotante) y el número enviado no es mayor que 0.7 (`score > 0.7` es falso). Los scores se comparan con tolerancia absoluta de 1e-9, nunca con igualdad binaria exacta.
    - **Gramática de fechas** (sección 9). Se aceptan `2026-01-15T15:00:00Z`, `2026-01-15T15:00:00.1Z`, `2026-01-15T15:00:00.123456Z`, `2026-01-15T10:00:00-05:00`, `2026-01-15T20:30:00+05:30` y `2026-01-15T15:00:00` (sin designador, como UTC), y las tres últimas formas equivalentes dan el mismo instante que `2026-01-15T15:00:00Z`. Se rechazan una fecha sin hora, el separador de espacio, `t` o `z` en minúscula, una fracción de siete dígitos, un offset sin dos puntos (`+0530`) o fuera de rango (`+24:00`, `+05:60`), el 30 de febrero, el 29 de febrero de un año no bisiesto, el mes 13, la hora 24, el segundo 60, espacios al principio o al final, un texto vacío y un valor que no es un texto. En el rango del instante UTC se aceptan `0001-01-01T00:00:00Z`, `0001-01-01T01:00:00+01:00` (equivale a `0001-01-01T00:00:00Z`), `9999-12-31T23:59:59.999999Z` y `9999-12-31T22:59:59.999999-01:00` (equivale a `9999-12-31T23:59:59.999999Z`), y se rechazan `0001-01-01T00:00:00+01:00`, `9999-12-31T23:59:59-01:00`, `0000-01-01T00:00:00Z` y un año de cinco dígitos. La batería se repite con la zona del proceso en `UTC`, `America/Bogota`, `America/New_York` y `Asia/Tokyo` con el mismo resultado.
    - **Lista y UUID.** Una lista vacía es una ejecución correcta, con cero `PATCH` y un resumen con los cuatro contadores en cero. Dos elementos con el mismo `id`, también con distinta capitalización, son un error de contrato global y no se envía ningún `PATCH`.
    - **Registro y detención.** Cada registro contiene etapa, `shipment_id` cuando existe, categoría, código HTTP cuando existe, motivo y acción adoptada, y ninguno contiene secretos ni cabeceras. Una condición de detención produce una ejecución fallida; las omisiones y los resultados 400 y 404 del `PATCH` no la hacen fallar por sí solos. Los `PATCH` se envían de uno en uno.
    - **Contrato de datos.** Cada función de entrada de «Contrato de datos de los fragmentos de WF2» (`referencia`, `validar`, `calcular`, `clasificar` y `resumir`) devuelve exactamente la estructura definida allí: las propiedades exactas, sin ninguna adicional y sin las que el contrato omite «cuando exista»; los tipos; los instantes y las duraciones como cadenas de enteros, incluidos un instante anterior a 1970 y uno mayor que 2^53 − 1; y los identificadores de etapa, categoría, acción y motivo. El `registro` y el `resumen` se prueban como estructuras independientes: un `resumen` no tiene las propiedades de un registro y no aparece en `registros`. Cada salida es JSON puro (`JSON.parse(JSON.stringify(salida))` es igual a la salida) y ninguna función modifica su entrada. Cada fila de las dos tablas de categorías se prueba con la categoría y la acción que le asigna ese contrato: en la consulta, el 200 con un error de contrato, un 401, un 403, un 503, otro 4xx, un 5xx, un 3xx, un timeout y un error de comunicación; en el `PATCH`, el 200 que cumple el contrato, el 200 que lo incumple, el 400, el 404, el 422, el 401, el 403, el 503, otro 4xx, un 5xx distinto de 503, un 3xx, un timeout y un error de comunicación. Las pruebas de `clasificar` cubren todos esos resultados del `PATCH`, también los que detienen la pasada. Ninguna función lanza una excepción ante una respuesta de forma inesperada (un cuerpo que no es JSON, `null`, una lista, un texto o una propiedad con otro tipo). Una lista con varios errores de contrato registra solo el primero según el orden de ese contrato, con una prueba por cada comprobación del orden que tenga además un error en una comprobación posterior. Las filas `no_reconocido` de las tablas de categorías y de «Errores de FastAPI en WF2», añadidas por F3a, no están en la batería de F2b ni las valida su oráculo: se prueban en F3b con pruebas complementarias («Errores de n8n y garantía mínima», F3a-P5).
    - **Reloj controlado.** La prueba de `referencia()` sustituye `Date.now` por un valor controlado, comprueba la cadena decimal esperada (con `Date.now()` igual a `1797638400123`, `"1797638400123000"`) y que `Date.now` se invoca exactamente una vez. `validar` y `calcular` se prueban con un `referencia_us` fijo en su entrada, sin sustituir ni leer el reloj.
    - **Primera condición incumplida.** Un Shipment que incumple varias condiciones de «Datos válidos para el cálculo de WF2» produce un único registro de omisión con el `motivo` de la primera según el orden 1–4, y la condición 1 comprueba `assigned_at` antes que `estimated_delivery`. Se prueba un Shipment que las incumple todas y uno por cada posición de la primera condición incumplida (la 1 con cada una de las dos fechas, la 2, la 3 y la 4), con todas las posteriores que puedan incumplirse también incumplidas, y que en cada caso el `motivo` es el identificador que le corresponde en la tabla de esa subsección.
    - **Contadores del resumen.** `resumir` se prueba únicamente con los resultados de pasadas que terminan sin detenerse: un 200 que cumple el contrato, un 400 y un 404. Se prueba una pasada de valores distintos entre sí (por ejemplo, 7 recibidos, 2 omitidos, 5 intentados y 3 actualizados, con un 400 y un 404 entre los intentados), comprobando los cuatro valores y las dos igualdades de «Resumen de la pasada»; una lista vacía y una lista cuyos Shipments se omiten todos (`patch_intentados` y `actualizados` en cero y `recibidos` igual a `omitidos`); y que un 400 y un 404 cuentan como intentados y nunca como actualizados. `recibidos` se prueba con `validar`: es el número de elementos de un 200 con una lista de objetos y es 0 con un timeout, un error de comunicación, un código distinto de 200 y un 200 cuyo cuerpo no es una lista de objetos. Un resultado que detiene la pasada (un 200 que incumple el contrato, un timeout, un error de comunicación y los demás) se prueba con `clasificar`, no con `resumir`, y ninguna prueba lo presenta como una pasada real que produce resumen.
    - **Prioridad.** Solo se admiten los valores exactos `normal`, `high` y `critical`. Se rechazan, con la omisión y el registro de «Datos válidos para el cálculo de WF2», `Critical`, `CRITICAL`, `High`, ` high` y `normal ` (con espacios), `urgent`, un texto vacío, `null`, un número, un booleano, un objeto y una lista. Un valor como `critical ` no se normaliza: se omite, no suma 0.2.
    - **Reloj inyectado y oráculo independiente.** Las pruebas de la lógica aislada inyectan un instante de referencia fijo (un reloj fijo): ninguna depende del reloj real. Calculan los valores esperados con un oráculo independiente del código bajo prueba, que no importa ni ejecuta ninguna función de `automation/wf2/wf2-logic.js` ni del código de los nodos, se escribe aparte con su propio método (por ejemplo, fracciones exactas con enteros) a partir de las fechas de entrada y del reloj fijo, y cuyo resultado se contrasta además con los valores literales de la tabla anterior. Una prueba sustituye `Date.now` por un espía y comprueba que la lógica pura no lo llama, y que `Date.now()` solo aparece en el fragmento del nodo «referencia», una vez por ejecución.
    - **Código real de los nodos.** Las pruebas extraen el código de los nodos Code de la exportación JSON, comprueban que coincide exactamente con la composición de «Composición del código de los nodos Code» (los fragmentos canónicos de `automation/wf2/wf2-logic.js` y sus adaptadores) y ejecutan el código extraído. Esta prueba necesita la exportación y queda fuera de la fase F2b («Fase F2b de WF2: lógica canónica aislada»): mientras la exportación no exista, las pruebas de lógica aislada ejecutan el texto de cada fragmento extraído de `wf2-logic.js` entre sus marcas y esta comprobación no se da por cumplida.
  - **Integración** (el workflow WF2 importado en un n8n real, con FastAPI real y un PostgreSQL desechable, con Shipments `in_transit` sembrados): cada Shipment válido recibe un `PATCH /api/shipments/{id}/risk` con el score esperado y su respuesta 200 devuelve el mismo `id` y ese score; cada Shipment que incumple una condición que la base de datos y FastAPI permitan sembrar no recibe ningún PATCH, queda registrado en la ejecución de n8n con su id y la condición incumplida y conserva su `delay_risk_score`; y los demás Shipments de la misma pasada sí se procesan. Además se prueban, de las filas de «Errores de FastAPI en WF2», las que FastAPI real permita provocar; las que no reproduce de forma determinista (por ejemplo 400, 404, 422, 5xx, códigos inesperados, timeout y errores de comunicación) se provocan con el proxy de inyección de fallos de la sección 9, solo en la instancia desechable. La integración comprueba además: que una condición de detención deja la ejecución en estado fallido en n8n, con el diagnóstico en los datos de la ejecución y sin más `PATCH`; que se conservan las ejecuciones correctas y las fallidas; que los `PATCH` son secuenciales; que la configuración de los nodos HTTP Request (timeout de 30.000 ms, sin reintentos, `Never Error`, `On Error: Continue` con una única salida y `Always Output Data` desactivado) es la de la sección 9; que la imagen de n8n tiene la versión exacta fijada, que su versión real se comprobó y que su digest declarado coincide con el de la imagen en ejecución («Identidad del entorno de n8n»); y que el resultado es el mismo con la zona de la instancia y la del workflow en `America/New_York`. Con `N8N_CONCURRENCY_PRODUCTION_LIMIT=1`, dos ejecuciones solapadas de WF2 no se ejecutan a la vez (mecanismo de integración). WF2 no se da por listo para producción ni para una instancia compartida mientras la exclusión entre ejecuciones («Concurrencia de ejecuciones de WF2») no esté decidida, implementada y probada con dos ejecuciones solapadas, programadas y manuales.
  - **Integración con n8n (fase F3b)** (el workflow de WF2 exportado e importado en la instancia desechable de n8n con la versión fijada, con FastAPI real y, para lo que FastAPI no reproduce de forma determinista, el proxy de inyección de fallos de la sección 9 o servidores auxiliares). Define las pruebas de «Fase F3b de WF2: implementación del workflow y validación real en n8n». Cada prueba se ejecuta y su resultado real se registra en el README de `automation/` con la identidad del entorno («Identidad del entorno de n8n»); ninguna se da por cumplida mientras no se haya ejecutado, y una respuesta generada por un servidor auxiliar o por el proxy nunca se registra como generada por FastAPI. Se clasifican así:

    **Obligatorias para cerrar F3b** (`M`):

    | Id | Prueba | Resultado esperado |
    |---|---|---|
    | M-01 | Registrar la identidad del entorno: versión de n8n, referencia de imagen declarada, digest de repositorio e identificador local de la imagen en ejecución, `typeVersion` de cada nodo, motor de expresiones configurado y lista de propiedades de la exportación | El digest declarado coincide con el digest de repositorio en ejecución; todo dato queda registrado; no se supone ninguna propiedad de la exportación |
    | M-02 | Sonda del HTTP Request en un workflow desechable que **no es WF2**, sin Shipments reales ni «resumen». `On Error: Continue (using error output)` y `On Error: Continue` son mutuamente excluyentes y se prueban por separado, cada uno con `Always Output Data` activado y desactivado (cuatro configuraciones), con `Never Error`, `Response Format: Text` y respuesta completa. Casos: 200 con lista, lista vacía, objeto, número, booleano, `null`, cadena JSON, texto que no es JSON y sin cuerpo; 4xx; 5xx; 3xx; `ECONNREFUSED`; timeout; credencial inexistente; URL sin esquema `http`; y URL con esquema pero mal formada. Cada salida activa conectada a un mismo nodo Code de sondeo | Por caso y configuración se registra: la salida de cada ítem; su estructura exacta saneada; el tipo de la propiedad de cuerpo o su ausencia; si un error trae `details`, si es objeto o `null` y qué valen `httpCode` y `body`; el número de ítems; cuántas veces se ejecuta el sondeo; y el estado final. Permite decidir F3a-P2, capturar los conjuntos de propiedades de «Adaptadores a n8n» y confirmar o descartar L-1 a L-6. No demuestra R-END ni el comportamiento de WF2 (M-03, M-10 y las pruebas funcionales) |
    | M-03 | Sonda de Loop Over Items: contenido y orden de la salida `done` con cero, uno y varios ítems y con iteraciones que devuelven cero o dos ítems | Queda determinado qué entrega `done` y qué ocurre con cero ítems; fija la forma del nodo «resumen» |
    | M-04 | Adaptador del `GET` (no una pasada completa de WF2): respuestas con listas de 0, 1, 3 y 1.000 elementos; un 200 con cuerpo no JSON, JSON mal formado o truncado, vacío, `null`, número, booleano, objeto, texto y cadena JSON; más de un ítem de entrada | Un solo ítem de entrada; el código se conserva; `cuerpo` sigue la tabla de «Adaptadores a n8n», con `null` distinto de cuerpo vacío; `error_de_contrato` donde corresponde, salvo la limitación de la cadena JSON, que se registra; `no_reconocido` si llega más de un ítem |
    | M-05 | `GET` con respuestas HTTP reales distintas de 200: 401, 403 y 503 de FastAPI y, desde un servidor auxiliar o el proxy, 500, 3xx con `Location`, 201, 204 y 429, registrando el origen de cada una. El 503 real lo produce FastAPI arrancado sin `N8N_API_KEY` ante una petición con solo `X-N8N-API-Key` (sección 10.4) | `resultado_inesperado` y `detener` con el código registrado, también sin cuerpo; no se sigue ninguna redirección; el 503 no es simulado |
    | M-06 | Adaptador del `PATCH`: 200 válido; 200 inválido (`id` ajeno, `delay_risk_score` ausente o distinto del enviado); 400, 404, 422, 401, 403, 503 real, 500 y 3xx | Categoría y acción de «Categorías y acciones» en cada caso |
    | M-07 | `ECONNREFUSED` real en el `GET` y en el `PATCH` (FastAPI caído o puerto cerrado) | `comunicacion`, `resultado_incierto`, ejecución fallida y se registra la estructura del ítem de error |
    | M-08 | Timeout real: 1.000 ms, y con 30.000 ms una respuesta a los 29 s y otra a los 31 s; cabeceras inmediatas con el cuerpo retrasado más allá del timeout | `timeout`; se registra qué mide el timeout («Verificación pendiente de WF2 en n8n») |
    | M-09 | Errores no reconocidos: (a) lanzados por el nodo antes de crear la petición (credencial inexistente, URL sin esquema `http` y expresión inválida); (b) de una petición ya creada (URL con esquema pero mal formada, conexión reiniciada y fallo de DNS) | Se registra la forma observada frente a la esperada: en (a), `{ error }` sin `details` (L-3), o el ítem de entrada si el nodo no captura el fallo (L-9); en (b), `{ error, details }` (L-2). En todos, `no_reconocido` o fallo nativo de n8n; ninguno se clasifica `timeout` ni `comunicacion`, aunque `details.httpCode` traiga un código. (a) y la URL mal formada no producen ninguna petición en el servidor |
    | M-10 | R-END y cardinalidad sobre el workflow: la exportación tal cual y copias desechables, cada una con un solo fallo inyectado: (a) un nodo entre «referencia» y «resumen», incluidos los dos HTTP Request y la salida `done`, deja de entregar ítems; (b) «referencia» no entrega ítems; (c) «resumen» entrega cero ítems, un ítem válido, varios ítems o un ítem inválido (una propiedad de más o de menos, o `recibidos` distinto de `omitidos` más `patch_intentados`); (d) «resumen» se ejecuta dos veces y cada ejecución entrega un ítem; (e) un HTTP Request se sustituye por un ítem vacío, uno de estructura desconocida y más de uno; (f) en la exportación que incluya la guardia candidata, la expresión se evalúa desde su rama, distinta de la de «resumen», con datos de ejecución de «resumen» disponibles y sin conexión descubrible entre la rama activa y ese nodo | R-END: solo terminan como correctas la exportación tal cual y (c) con un ítem válido; (a), (b), el resto de (c) y (d) deben terminar como fallidas. (e): `no_reconocido`, detención y ningún `PATCH` posterior. Por lo leído y evaluado, la guardia candidata detectaría (a), (b) y «resumen» con cero o varios ítems, y **no** un ítem inválido ni (d). (f): se comprueba el resultado real de `$('resumen').isExecuted && $('resumen').all().length === 1` y que `all()` lee la salida `0` sin error de conexión; según el código, con un único ítem es verdadera. **Pendiente de ejecución:** ni la lectura del código ni las pruebas sintéticas la dan por superada. Mientras un caso termine como correcto sin un único resumen válido, R-END no se cumple y F3b no se cierra |
    | M-11 | Correlación: seis Shipments con scores distintos entre sí y retardos distintos; respuestas por ruta (200 con eco, 400 y 404), un timeout en un Shipment y, en otra ejecución, un 200 con el `id` de otro Shipment | Cada registro lleva el `shipment_id` y el código de su Shipment; el score enviado coincide con el del eco; el 200 con `id` ajeno detiene la pasada y no se envían los `PATCH` siguientes |
    | M-12 | Secuencialidad: cinco Shipments y un proxy que registra el inicio y el fin de cada petición | Ninguna petición empieza antes de que termine la anterior y el orden es el de la lista |
    | M-13 | Lista vacía | Ejecución correcta; «resumen» una vez y un único resumen válido, con los cuatro contadores en cero; ningún `PATCH` |
    | M-14 | Todos los Shipments omitidos por sus datos | Ejecución correcta; un único resumen válido, con `recibidos` igual a `omitidos`; ningún `PATCH` |
    | M-15 | Pasada mixta: 7 recibidos, 2 omitidos, 5 `PATCH` con 3 actualizados, un 400 y un 404 | Un único resumen válido, `{7, 2, 5, 3}`; las ejecuciones del nodo `PATCH`, de «clasificación» y los ítems de `done` son 5; el orden de los resultados es el de `para_calcular`; se cumplen las igualdades de «Resumen de la pasada» |
    | M-16 | Detención durante el bucle: en el primer, en un intermedio y en el último `PATCH`, con 422, 401, 403, 503, 500, timeout y un 200 inválido | Ejecución fallida; ningún `PATCH` posterior; «resumen» sin ejecuciones; ningún ítem con la forma de un resumen |
    | M-17 | Detención en la consulta y en cada comprobación de contrato de la validación | Ejecución fallida; ningún `PATCH` |
    | M-18 | Reloj: una captura por ejecución; mismo `referencia_us` en todos los Shipments; un Shipment asignado entre la captura y el `GET` | «referencia» se ejecuta una vez; el Shipment se omite con `assigned_at_posterior_a_la_referencia` sin error |
    | M-19 | Fidelidad del código de los nodos: V-1, V-2 y V-3 de «Composición del código de los nodos Code» sobre la exportación real | El código de cada nodo es exactamente la composición esperada |
    | M-20 | V-4: los adaptadores con los datos de entrada capturados, incluidos los de estructura no reconocida, y con entradas sintéticas: enteros fuera del rango habitual (600 y 999) en la consulta y en el `PATCH`; respuestas con cuerpo número, booleano, `null`, ausente, objeto y array; errores `{ error }` de texto; y errores `{ error, details }` con `details` igual a `null`, con `body` en `null` y `httpCode` igual a un código de error, y sin `httpCode` ni `body` | Resultados iguales a los esperados: 600 y 999 dan `resultado_inesperado` con su `codigo_http`; objeto y array, `no_reconocido`; un `error` de texto, `no_reconocido`; en `{ error, details }` la clasificación depende solo de `error`, y `details` no llega a `codigo_http`. Son datos sintéticos, no respuestas observadas |
    | M-21 | V-5 y V-6: ausencia de HTTP, de acceso a credenciales y de secretos en los nodos Code, y su configuración | Ninguna coincidencia |
    | M-22 | Valor centinela de `N8N_API_KEY` presente solo en la instancia desechable: buscarlo en la exportación, en los registros, en el resumen, en el mensaje de Stop And Error y en los datos de ejecución, incluidas ejecuciones con `ECONNREFUSED` y timeout, cuyo ítem de error procede del cliente HTTP | No aparece en nada que WF2 produce; se documenta qué conserva n8n de crudo |
    | M-23 | La configuración exportada de los dos nodos HTTP Request frente a la sección 9 y a «Salidas y formato de respuesta de los nodos HTTP Request» | Coincide, incluidos `typeVersion`, `Execute Once`, las redirecciones desactivadas, `On Error: Continue`, `Always Output Data` desactivado y la conexión de la única salida principal de cada HTTP Request al adaptador correspondiente; también las conexiones de entrada de «resumen» (solo las dos del flujo); si F3a-P3 adopta la guardia, también `executionOrder`, su origen, conexiones, expresión y posición |
    | M-24 | La URL y el body del `PATCH` | Usan solo el ítem de entrada de su nodo, sin leer otros nodos |

    **Previas a la producción** (`P`): no forman parte del cierre de F3b.

    | Id | Prueba |
    |---|---|
    | P-01 | Dos ejecuciones programadas solapadas con `N8N_CONCURRENCY_PRODUCTION_LIMIT=1`, y una manual con una programada, para documentar lo que el mecanismo no cubre |
    | P-02 | La solución de exclusión que se decida, con dos ejecuciones solapadas, programadas y manuales («Concurrencia de ejecuciones de WF2») |
    | P-03 | La decisión sobre el límite de espera de bloqueo del `PATCH` de riesgo y, si se acota, su prueba con una fila bloqueada más allá del timeout |
    | P-04 | La vigilancia de R-END que se decida (F3a-P7), provocando en la instancia desechable una ejecución correcta sin un único resumen válido (en una copia sin el mecanismo preventivo, o con un fallo que este no cubra) y comprobando que se detecta; y la conservación de ejecuciones («Registro de ejecuciones de n8n y conservación») |

    **Extendidas** (`X`): robustez adicional, que no condiciona F3b. Fallos no observados todavía que M-09 no incluye (por ejemplo, TLS o `ETIMEDOUT`), pasadas completas de WF2 con 1.000 y con 5.000 Shipments, repetición de M-02 y M-11 para detectar un comportamiento no determinista, `Always Output Data` dentro del bucle, contraste de la correlación con el índice de ejecución, horarios de verano de `America/New_York`, una ejecución disparada por el Schedule Trigger real y el reinicio de n8n con una ejecución en curso.
- La migración que establece `orders.created_at` como NOT NULL sigue el procedimiento de migraciones SQL manuales que ya existe en el proyecto: un archivo numerado en `backend/migrations/`, con la guarda que aborta la transacción sin modificar datos, aplicado a mano con `psql -v ON_ERROR_STOP=1`. No se introduce Alembic ni otro framework de migraciones. Esa migración real se prueba contra un PostgreSQL desechable (por ejemplo, reutilizando el aislamiento del harness PostgreSQL que ya existe en `backend/tests/pg_concurrency/`), con el archivo SQL aplicado tal cual, y las pruebas verifican: (1) con una tabla `orders` sin filas con `created_at` nulo, la migración se completa, los datos no cambian y la columna queda NOT NULL; (2) con al menos una fila con `created_at` nulo, la migración se detiene con error sin modificar ningún dato: todas las filas, incluidas las nulas, quedan idénticas y la columna sigue admitiendo NULL; (3) una vez aplicada la restricción, un INSERT y un UPDATE con SQL directo que ponen `created_at` en NULL son rechazados por la base de datos con un error de integridad (violación de NOT NULL), sin depender de que el cliente o el ORM proporcione `created_at`. Las pruebas en SQLite pueden usarse como complemento, pero no sustituyen la validación en PostgreSQL.
- La garantía FIFO de extremo a extremo (sección 6) se demuestra contra un PostgreSQL desechable, bajo READ COMMITTED (la prueba comprueba `SHOW transaction_isolation` en la conexión usada), con las pruebas siguientes. Ninguna impone un resultado HTTP que la garantía no exige:
  - Invariante con un Shipment anterior (A) y uno posterior (B) pendientes y dos asignaciones concurrentes: nunca queda B asignado mientras A sigue `pending`. El resultado de B depende de qué petición adquiere primero el punto de serialización y de los recursos disponibles, no del orden en que las peticiones se envían ni llegan al servidor. «Disponible» significa vehículo con `status = available` y conductor con `status = available`, sin bloqueo de fila de otra transacción, y cada escenario fija los recursos de antemano:
    - A adquiere primero el punto y hay al menos dos vehículos y dos conductores disponibles: A recibe 200 con `assignment_created: true` y B, tras esperar el punto, también.
    - A adquiere primero y hay exactamente un vehículo y al menos dos conductores disponibles, o al menos dos vehículos y exactamente un conductor disponible: A recibe 200 con `assignment_created: true`; B recibe 400 y queda `pending` sin vehículo ni conductor reservados.
    - A adquiere primero y no hay vehículos disponibles o no hay conductores disponibles: A recibe 400 y B recibe 409, porque A sigue `pending`.
    - B adquiere primero, con cualquier disponibilidad de recursos: B recibe 409 sin modificar nada; A, que adquiere el punto después, recibe 200 con `assignment_created: true` si hay al menos un vehículo y un conductor disponibles, y 400 si no.
    - En la variante determinista el orden de adquisición se fuerza reteniendo la transacción que adquiere primero el punto. En la variante de carrera no se retiene ninguna petición: la prueba registra cuál adquirió primero el punto, acepta solo los resultados anteriores que corresponden a ese orden de adquisición y a los recursos fijados, y en cada iteración comprueba el estado persistido final: ningún B asignado con A `pending`, como máximo un `assignment_created: true` por Shipment, ningún recurso reservado por una respuesta 400 o 409 y un único evento `status_changed` por asignación efectiva.
  - El posterior no adelanta al anterior aunque el anterior esté bloqueado por otra transacción (por ejemplo, una cancelación sin confirmar) ni aunque haya recursos para ambos: recibe 409. Un 409 no modifica Shipment, Order, vehículo ni conductor, no publica eventos y no devuelve `assignment_created: true`.
  - Una creación de pedido sin confirmar mantiene en espera a las asignaciones y, al confirmarse, su Shipment queda detrás de los pendientes anteriores.
  - Con dos creaciones concurrentes, el orden de `created_at` coincide con el orden de confirmación y cada `created_at` es estrictamente mayor que el mayor anterior, incluso cuando el mayor `created_at` existente es posterior al reloj de la base de datos. Una creación cuya transacción empezó antes que otra, pero que obtiene el punto de serialización después, recibe un `created_at` mayor (la prueba falla si se usa el inicio de la transacción). El valor se almacena en UTC con una sesión cuya zona horaria no es UTC.
  - Una cancelación del primero concurrente con la asignación del segundo da 409 hasta que la cancelación se confirma y después deja al segundo asignable.
  - Cancelación y asignación del mismo Shipment (mutación M3). La cancelación del pedido de A retiene la fila de A sin confirmar y después se lanza la asignación de A, que adquiere el punto de serialización y espera la fila de A. Al confirmarse la cancelación, la asignación responde 200 con `assignment_created: false`, no reserva recursos y no publica ningún evento de asignación, y A termina `cancelled`, nunca `assigned` después de `cancelled`. Esta prueba pasa sin mutación y falla, con un código de detección propio, con la mutación M3, que elimina el `FOR UPDATE` sobre el Shipment en `assign`: sin ese bloqueo la asignación lee A como `pending`, espera al UPDATE y, al confirmarse la cancelación, lo sobrescribe y A termina `assigned`. M3 deja de exigirse como detectable con dos asignaciones del mismo Shipment (T3-C): el punto de serialización ya las serializa y en ese escenario la mutación es equivalente. El bloqueo de fila sigue siendo necesario porque cancelar, cambiar el estado y actualizar el riesgo no toman el punto.
  - Un Shipment `pending` con `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` no nulos recibe 500 al asignarse, nunca 200, aunque sea el siguiente de la cola y haya recursos disponibles, sin modificar nada ni publicar eventos. Se prueba con cada campo por separado (solo `vehicle_id`, solo `driver_id`, solo `assigned_at`, solo `estimated_delivery`) y con los cuatro a la vez, y los Shipments posteriores reciben 409.
  - Límites de espera y de duración (sección 6), con los parámetros de la aplicación y valores reducidos solo para la prueba, contra un PostgreSQL desechable cuya versión se registra (`SHOW server_version`): (i) con el punto retenido por otra transacción, la asignación y la creación de pedido responden 500 al agotarse `lock_timeout`, no modifican nada, no publican eventos y no programan el aviso a n8n, y la transacción que lo retiene sigue reteniéndolo, porque `lock_timeout` no la limita; (ii) dos esperas consecutivas, cada una menor que `lock_timeout` aunque su suma no lo sea, no fallan, porque el límite es por adquisición; (iii) una transacción que retiene el punto con una sentencia más larga que `statement_timeout` es cancelada, se revierte y deja el punto libre; (iv) una transacción que retiene el punto y queda inactiva más allá de `idle_in_transaction_session_timeout` es terminada por el servidor, no deja cambios y deja el punto libre; (v) la asignación y la creación de pedido ejecutan, desde que adquieren el punto hasta el commit, como máximo un número fijo de sentencias que no depende de los datos (la prueba las cuenta), porque la cota N × (`statement_timeout` + `idle_in_transaction_session_timeout`) lo supone; (vi) la cota calculada con los valores configurados se compara con el timeout con que WF1 espera la respuesta de la asignación y el resultado se registra en el README (recomendación de configuración, no garantía de respuesta); además, cuando la respuesta HTTP se retrasa más que ese timeout mientras la transacción se confirma en PostgreSQL, WF1 registra un resultado incierto, no reintenta y no vuelve a asignar en la pasada siguiente un Shipment que ya no esté `pending`; (vii) en PostgreSQL 17 o posterior, una transacción de muchas sentencias cortas que supera `transaction_timeout` es terminada, y con `transaction_timeout` menor o igual que `statement_timeout` o `idle_in_transaction_session_timeout` actúa `transaction_timeout`; en versiones anteriores la prueba de entorno comprueba que `transaction_timeout` no existe y que el contrato no depende de él.
  - Se cumple el orden de resolución de la sección 7 (404, idempotencia con `assignment_created: false`, inconsistencia de datos, 409, 400, 200 con `assignment_created: true`): un Shipment ya asignado, en tránsito, entregado o cancelado nunca recibe 409 y un pendiente que no es el siguiente recibe 409 aunque no haya recursos.
  - Webhook y Cron, o dos Crons, sobre la misma cola nunca asignan fuera de orden.
  - Las pruebas fallan si se elimina el punto de serialización o si `created_at` se genera antes de adquirirlo (mutaciones del harness). Las pruebas de concurrencia PostgreSQL existentes y sus mutaciones que suponen que dos Shipments distintos compiten en paralelo y que el perdedor no espera (T3-D, T3-D-b, T3-E y la mutación M2) se rediseñan para el comportamiento serializado, y cada mutación sigue demostrando que su prueba falla por la razón esperada (M3, con la prueba de cancelación y asignación del mismo Shipment).
  - Las pruebas en SQLite solo complementan la lógica de posición, de 409 y de inconsistencia, no la concurrencia.
- La cancelación de un Shipment `pending` con datos de asignación (sección 6) tiene pruebas de: la cancelación normal con los cuatro campos nulos (200, estado terminal, un evento); cada uno de `vehicle_id`, `driver_id`, `assigned_at` y `estimated_delivery` no nulo por separado y varias combinaciones, incluidos los cuatro a la vez, con respuesta 500; que tras el rechazo Order, Shipment (incluidos sus cuatro campos), Vehicle y Driver permanecen idénticos, con el vehículo y el conductor de otro Shipment activo todavía `in_use` y `busy`; que se revierte la transacción sin commit, no se publica ningún evento y no se invoca el estado terminal; que el log incluye el id del Shipment y exactamente los campos no nulos; que no se repara nada (una segunda petición responde igual); que pedir otro `status` sigue siendo 400; y que la cancelación desde `assigned` e `in_transit`, con los cuatro campos fijados, conserva su comportamiento (200, recursos liberados, un evento).
- WF1 (sección 9) se demuestra contra FastAPI real, con pruebas de: el Webhook rechaza un aviso sin `X-Webhook-Secret` válido sin llamar a FastAPI; responde 400 mediante Respond to Webhook y no llama a FastAPI ante un payload incompleto (sin `order_id`, sin `shipment_id`, cuerpo vacío o no JSON), ante un payload con campos adicionales (por ejemplo `event` u otro campo desconocido) y ante un `order_id` o `shipment_id` con UUID inválido (texto que no es UUID, longitud incorrecta, caracteres no hexadecimales, `null` o un número); con un payload válido responde 200 y la asignación continúa después de responder, también cuando tarda más que el timeout del aviso; solo llama a `POST /api/shipments/{id}/assign` con el `shipment_id` recibido; registra una asignación nueva solo cuando `assignment_created` es `true`; ante un 400 el Shipment sigue `pending` y el Cron lo recupera; ante un 404, un 5xx distinto de 503 y un timeout o error de comunicación registra respectivamente resultado inexistente, fallo y resultado incierto, no registra asignación nueva, no reintenta y continúa con el siguiente Shipment, y la pasada siguiente consulta solo `status=pending` y no reintenta un Shipment que ya no lo esté (por ejemplo, uno que FastAPI asignó antes de un timeout, o cuya transacción PostgreSQL confirmó y cuya respuesta HTTP no llegó a n8n), y si el Shipment que falló sigue `pending` el siguiente recibe 409; ante un 409 el Webhook no reintenta, no registra asignación nueva y finaliza, y el Cron registra el rechazo por la cola FIFO, detiene la pasada, no continúa con la lista anterior y no reintenta de inmediato, y la ejecución siguiente consulta de nuevo la cola; ante un código HTTP no contemplado (por ejemplo 201, 302, 405, 422 o 429) el Cron registra un resultado inesperado, detiene la pasada, no lo interpreta como éxito y no reintenta de inmediato; ante un 200 con estructura inválida, campos obligatorios ausentes o de tipo incorrecto, un `id` distinto del `shipment_id` solicitado, un `order_id` distinto del recibido en el aviso (solo en el Webhook, que es el flujo que lo conoce; el Cron no lo contrasta), `assignment_created: true` sin `status: assigned` o sin `vehicle_id` y `driver_id` no nulos, o `assignment_created: false` con `status: pending`, registra un error de contrato, no registra una asignación nueva y detiene la pasada (en el Webhook, finaliza); solo un 200 válido con `assignment_created: true` y los datos esperados se registra como asignación nueva; el Cron consulta solo `status=pending`, procesa en el orden definido y termina la pasada al primer 400, 401, 403, 503, 409, resultado inesperado o error de contrato; Webhook y Cron concurrentes sobre el mismo Shipment producen una sola asignación y un solo registro de asignación nueva; la lógica de WF1 se ramifica solo por el código HTTP y `assignment_created`, nunca por `message`; y ninguna llamada usa un JWT ni otra credencial distinta de `X-N8N-API-Key`. La validación extremo a extremo del Webhook (Respond to Webhook) se realiza en la versión de n8n instalada y su resultado queda registrado en el README de `automation/`.
- Las exportaciones finales de WF1 y WF2 están versionadas en `automation/` y no contienen valores de credenciales. En la exportación de WF2, cada nodo Code contiene el texto de «Composición del código de los nodos Code» (su fragmento canónico de `automation/wf2/wf2-logic.js` y su adaptador), ningún nodo Code realiza HTTP ni accede a credenciales o a PostgreSQL, y la configuración de los nodos HTTP Request coincide con la de la sección 9. Un prototipo parcial de WF2 no cuenta como WF2 hasta que su auditoría esté registrada en el README de `automation/` y el workflow cumpla el contrato completo (sección 9). La conservación de ejecuciones de n8n está configurada, documentada en el README y verificada en la instancia (sección 9). WF3 permanece inactivo y no forma parte de esta Definition of Done (sección 9). WF2 cumple además los criterios de cierre de F3b y los de preparación para producción de «Criterios de cierre de F3a, F3b y de preparación para producción» (sección 9).
- `docker compose up --build` levanta los servicios definidos en `docker-compose.yml`. La configuración inicial manual de n8n (sección 9) está documentada en el README, incluidas las dos formas de `N8N_WEBHOOK_URL`: `http://n8n:5678/webhook` dentro de compose y `http://localhost:5678/webhook` con FastAPI en el host. Mientras requiera pasos manuales, el proyecto no declara automatización completa.
- El README explica cómo correrlo y qué decisiones se tomaron, y por qué.
- Puedes explicar cada decisión de este documento sin tenerlo abierto.

---

## 15. Cómo usar este documento con varios chats de IA
- Este documento es la única fuente de verdad. Ningún chat/agente decide un endpoint, campo o workflow por su cuenta.
- Si algo debe cambiar, se actualiza aquí primero, después se propaga al código.
- Idealmente un solo hilo mantiene el contexto completo del proyecto; los demás reciben tareas puntuales citando la sección exacta de este documento (ej. "implementa POST /api/orders tal como está en la sección 7").
