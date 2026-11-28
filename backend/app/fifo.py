"""Punto de serializacion de la cola FIFO de pendientes (secciones 6, 7 y 14 del master spec).

Crear un pedido y asignar un Shipment toman, antes de cualquier bloqueo de fila, UNA unica
exclusion mutua de PostgreSQL de ambito de transaccion (`pg_advisory_xact_lock`) con una
clave fija. La mantienen hasta el commit o el rollback; la liberacion es automatica. Cancelar,
cambiar el estado y actualizar el riesgo NO la toman (solo retiran Shipments de la cola o no
tocan su orden), por eso `assign` conserva ademas el FOR UPDATE del Shipment.

Contrato que implementa este modulo:
  * Se adquiere en la MISMA Session y transaccion en la que el endpoint ejecuta despues todas sus
    lecturas y escrituras. Las lecturas que deciden la operacion van en sentencias POSTERIORES a la
    adquisicion (READ COMMITTED: instantanea nueva por sentencia).
  * Antes de adquirirla se fijan, solo para esa transaccion (`set_config(..., true)`), los limites
    `lock_timeout`, `statement_timeout` e `idle_in_transaction_session_timeout`. Sus valores los
    elige el operador (Settings, sin valor por defecto): con PostgreSQL, si falta alguno o no es
    mayor que cero se lanza FifoConfigError y nunca se cae a "sin limite".
  * `lock_timeout` limita CADA espera de bloqueo (el punto o una fila); no limita la duracion total
    de la peticion ni el tiempo que se retiene un bloqueo ya adquirido. La retencion la acotan
    `statement_timeout` e `idle_in_transaction_session_timeout` sobre un numero fijo de sentencias
    por operacion (ver README del backend). `transaction_timeout` no existe en PostgreSQL 16.
  * En SQLite (pruebas unitarias) el bloqueo no existe y se omite: solo se prueba la logica de
    posicion, de 409 y de inconsistencia, no la concurrencia.

`orders.created_at` se genera aqui, DESPUES de adquirir el punto: reloj de PostgreSQL en el
momento de la sentencia (`clock_timestamp()`, no `now()`, que es el inicio de la transaccion), en
UTC explicito, y siempre estrictamente mayor que el mayor created_at existente.
"""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Order

logger = logging.getLogger("cargoflow.fifo")

# Clave reservada de la cola FIFO (bigint con signo). Constante de la aplicacion: no se deriva de
# datos del cliente y ningun otro codigo usa advisory locks con ella. ASCII "CFFIFOQ1".
FIFO_QUEUE_LOCK_KEY = 0x43464649464F5131

FIFO_INTERNAL_ERROR_DETAIL = "Error interno del servidor"

_LIMIT_SETTINGS = (
    # (nombre del parametro de PostgreSQL, atributo de Settings, variable de entorno)
    ("lock_timeout", "fifo_lock_timeout_ms", "FIFO_LOCK_TIMEOUT_MS"),
    ("statement_timeout", "fifo_statement_timeout_ms", "FIFO_STATEMENT_TIMEOUT_MS"),
    (
        "idle_in_transaction_session_timeout",
        "fifo_idle_in_transaction_timeout_ms",
        "FIFO_IDLE_IN_TRANSACTION_TIMEOUT_MS",
    ),
)


class FifoConfigError(RuntimeError):
    """Falta (o no es valido) un limite transaccional obligatorio de la cola FIFO."""


def is_postgresql(db: Session) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def fifo_limits() -> dict:
    """Valores (ms) de los tres limites; falla claramente si falta alguno o no es > 0."""
    values, problems = {}, []
    for pg_name, attr, env_name in _LIMIT_SETTINGS:
        value = getattr(settings, attr, None)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            problems.append(f"{env_name} (para {pg_name})")
        else:
            values[pg_name] = value
    if problems:
        raise FifoConfigError(
            "Configuracion FIFO incompleta: defina un entero > 0 (milisegundos) en "
            + ", ".join(problems)
            + ". No hay valores por defecto: el spec exige limites explicitos elegidos por el operador."
        )
    return values


def acquire_queue_point(db: Session) -> None:
    """Fija los limites de la transaccion y adquiere el punto de serializacion (PostgreSQL).

    Debe ser lo PRIMERO que hace la operacion tras la autenticacion: ninguna consulta de Shipment,
    Order, Vehicle o Driver puede ir antes. Son exactamente 2 sentencias SQL (el N de la cota).
    """
    if not is_postgresql(db):
        return
    limits = fifo_limits()
    db.execute(
        text(
            "SELECT set_config('lock_timeout', :lock_timeout, true), "
            "set_config('statement_timeout', :statement_timeout, true), "
            "set_config('idle_in_transaction_session_timeout', :idle_timeout, true)"
        ),
        {
            "lock_timeout": f"{limits['lock_timeout']}ms",
            "statement_timeout": f"{limits['statement_timeout']}ms",
            "idle_timeout": f"{limits['idle_in_transaction_session_timeout']}ms",
        },
    )
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": FIFO_QUEUE_LOCK_KEY})


def next_order_created_at(db: Session) -> datetime:
    """created_at del nuevo Order. Llamar SIEMPRE despues de `acquire_queue_point`.

    PostgreSQL: GREATEST(clock_timestamp() en UTC, MAX(orders.created_at) + 1 microsegundo), asi es
    estrictamente mayor que el maximo existente aunque el reloj retroceda o haya fechas futuras
    (GREATEST ignora NULL: con la tabla vacia vale el reloj). Se lee y se devuelve como datetime
    naive UTC (la columna es `timestamp without time zone`, precision 6); nunca el reloj de
    Python, nunca now() y nunca dependiente del TimeZone de la sesion.

    SQLite: equivalente de prueba en Python; no pretende demostrar la garantia.
    """
    if is_postgresql(db):
        return db.execute(
            text(
                "SELECT GREATEST(clock_timestamp() AT TIME ZONE 'UTC', "
                "(SELECT MAX(created_at) FROM orders) + interval '1 microsecond')"
            )
        ).scalar_one()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    latest = db.execute(select(func.max(Order.created_at))).scalar_one()
    if latest is not None:
        now = max(now, latest + timedelta(microseconds=1))
    return now


def to_internal_error(db: Session, exc: BaseException, operation: str) -> HTTPException:
    """Convierte un fallo de base de datos (limite agotado, sesion terminada) o de configuracion
    en una respuesta 500 contractual: rollback (si aun es posible), log y HTTPException(500).

    Sin esto, un OperationalError no seria una respuesta 500 observable (TestClient lo relanza).
    Por contrato un 500 nunca se confunde con 503 (reservado a la identidad de servicio).
    """
    try:
        db.rollback()
    except Exception:  # noqa: BLE001 - la sesion puede estar invalida (sesion terminada por PostgreSQL)
        logger.warning("%s: no se pudo hacer rollback tras el fallo", operation, exc_info=True)
    pgcode = getattr(getattr(exc, "orig", None), "pgcode", None)
    logger.error("%s: fallo interno (%s, pgcode=%s)", operation, type(exc).__name__, pgcode, exc_info=True)
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=FIFO_INTERNAL_ERROR_DETAIL)


# Excepciones que las dos operaciones del punto convierten en 500 (ver to_internal_error).
FIFO_FAILURES = (DBAPIError, FifoConfigError)
