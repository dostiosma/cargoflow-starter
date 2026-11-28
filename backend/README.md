# Backend — FastAPI

Sprint 1: auth + modelo de datos (secciones 5-7 del master spec).

## Local
```
pip install -r requirements.txt
cp ../.env.example ../.env
uvicorn app.main:app --reload
```

## Tests
```
pytest
```
Los tests usan SQLite en memoria (no necesitan Postgres corriendo).

## Estado
- [x] Modelo de datos (users, drivers, vehicles, orders, shipments)
- [x] POST /api/auth/login
- [ ] CRUD de orders/shipments/vehicles/drivers -- resto del Sprint 1

## Cola FIFO estricta y límites de PostgreSQL (master spec, secciones 6, 7 y 14)

Crear un pedido y asignar un Shipment toman **un único punto de serialización** (`pg_advisory_xact_lock`, clave fija
en `app/fifo.py`) antes de cualquier bloqueo de fila y lo mantienen hasta el commit o el rollback. Cancelar, cambiar el
estado y actualizar el riesgo **no** lo toman (por eso `assign` conserva el `FOR UPDATE` del Shipment). El orden de la
cola es `orders.created_at ASC, shipments.id ASC`, y `created_at` lo genera siempre FastAPI **después** de adquirir el
punto: `GREATEST(clock_timestamp() AT TIME ZONE 'UTC', MAX(created_at) + 1 microsegundo)`.

### Variables obligatorias con PostgreSQL (sin valor por defecto)

Se fijan solo para la transacción que toma el punto (`set_config(..., true)`). Con PostgreSQL, si falta alguna o no es un
entero > 0, crear pedidos y asignar responden 500 (nunca caen a «sin límite»); con SQLite (pruebas) no se usan.

| Variable (milisegundos) | Parámetro de PostgreSQL | Qué acota |
|---|---|---|
| `FIFO_LOCK_TIMEOUT_MS` | `lock_timeout` | **cada** espera de bloqueo (el punto o la fila de un Shipment). No limita la duración total de la petición ni el tiempo que se retiene un bloqueo ya adquirido |
| `FIFO_STATEMENT_TIMEOUT_MS` | `statement_timeout` | cada sentencia (incluidas las esperas de bloqueo dentro de ella) |
| `FIFO_IDLE_IN_TRANSACTION_TIMEOUT_MS` | `idle_in_transaction_session_timeout` | el tiempo entre sentencias con la transacción abierta (p. ej. un cliente detenido) |

**Los valores los elige el operador y siguen pendientes de decisión**: este repositorio no propone valores de producción.
Anótelos aquí, junto con la versión real de PostgreSQL (`SHOW server_version`), cuando los decida.

- **Cota de retención del punto**: asignar ejecuta como máximo **11** sentencias desde que adquiere el punto hasta el commit y
  crear un pedido **5**, sin depender de los datos (lo verifica `tests/pg_concurrency/test_t3j_limits.py`). La retención total queda
  acotada por `N × (statement_timeout + idle_in_transaction_session_timeout)` con N = 11.
- `transaction_timeout` **no existe en PostgreSQL 16** (solo desde 17): el contrato no depende de él. Si algún día se usa, el
  límite más largo entre él y `statement_timeout`/`idle_in_transaction_session_timeout` queda sin efecto cuando es menor o igual.
- Esa cota protege la transacción y los bloqueos de PostgreSQL; **no garantiza la duración total de la petición HTTP** ni que n8n
  reciba una respuesta antes de agotar su timeout. Un timeout de WF1 es un resultado **incierto** (PostgreSQL pudo confirmar y perderse
  la respuesta): WF1 no lo reintenta y el siguiente ciclo del Cron consulta de nuevo los pendientes. Se recomienda (no se garantiza) que
  la cota sea menor que el timeout con que WF1 espera la respuesta de la asignación. **Ese timeout de WF1 aún no existe** en el repositorio
  (los workflows no están implementados) y no debe confundirse con el del aviso FastAPI → n8n.
- Un límite agotado responde **500** (nunca 503, reservado a la identidad de servicio deshabilitada), con rollback, sin eventos y, en
  `POST /api/orders`, sin pedido ni aviso.

### Migración `0003` y datos

`orders.created_at` pasa a `NOT NULL` y sin default. Antes de aplicar `backend/migrations/0003_orders_created_at_not_null.sql` en una base
con datos, registre (solo lectura): el conteo de `created_at` nulos (debe ser 0; la migración aborta sin modificar nada si no lo es), el mayor
`created_at` existente (un valor posterior al instante actual **no impide** el orden, los pedidos nuevos se encadenan detrás de él, pero se
reporta y no se corrige), el tipo y la precisión de la columna (debe ser `timestamp without time zone` con precisión 6) y `SHOW TimeZone`.
No se reescriben fechas. Un `Shipment` `pending` con `vehicle_id`, `driver_id`, `assigned_at` o `estimated_delivery` no nulos es una
inconsistencia de datos: `assign` responde 500 y la cola queda detenida detrás de él hasta que se corrijan los datos a mano **verificando antes**
las referencias de `vehicle_id` y `driver_id` (cancelar su pedido libera los recursos que referencia, que podrían estar usados por otro envío activo).

Consulta de solo lectura útil antes de desplegar:

```sql
SELECT id FROM shipments
 WHERE status = 'pending'
   AND (vehicle_id IS NOT NULL OR driver_id IS NOT NULL OR assigned_at IS NOT NULL OR estimated_delivery IS NOT NULL);
```

### Pruebas

- SQLite / unitarias (sin base de datos): `cd backend && python -m pytest` (incluye `tests/test_fifo_queue.py`).
- PostgreSQL desechable: **solo** con `python infrastructure/test-db/pg_test_db.py suite` y `... mutations`; nunca contra la base de desarrollo.
