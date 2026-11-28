"""T3-J -- limites de espera y de duracion del punto de serializacion (spec secciones 6 y 14).

  (i)   lock_timeout limita CADA espera de bloqueo y NO el tiempo que se retiene uno ya adquirido:
        con el punto retenido por otra transaccion, asignar y crear pedidos responden 500 al agotarse,
        sin modificar nada, sin eventos y sin programar el aviso a n8n; el retenedor sigue reteniendo.
  (ii)  Dos esperas consecutivas, cada una MENOR que lock_timeout aunque su suma no lo sea, no fallan.
  (iii) Un retenedor con una sentencia mas larga que statement_timeout es cancelado y libera el punto.
  (iv)  Un retenedor inactivo mas alla de idle_in_transaction_session_timeout es terminado por el
        servidor y libera el punto.
  (v)   Asignar y crear ejecutan, desde el punto hasta el commit, un numero FIJO de sentencias que
        no depende de los datos: la cota N x (statement_timeout + idle_in_transaction_session_timeout)
        lo supone.
Los valores se REDUCEN solo aqui; la aplicacion usa los mismos parametros que en produccion.
"""
import threading
import time

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import app.fifo as fifo
from app.config import settings

from .fifo_checks import require_blocked
from .harness import InstrumentedSession

pytestmark = pytest.mark.pg_concurrency


def _limits(monkeypatch, **ms):
    for name, value in ms.items():
        monkeypatch.setattr(settings, f"fifo_{name}_ms", value)


def test_t3j_lock_timeout_gives_500_for_assign_and_create_while_the_holder_keeps_the_point(harness, monkeypatch):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    s1 = seeded.shipment_ids[0]
    _limits(monkeypatch, lock_timeout=300)
    before = h.state()
    holder = h.new_holder("H").hold_point()

    ra = h.start("A", s1).result()
    rc = h.start_create("C").result()

    for r in (ra, rc):
        assert r.status == 500 and r.detail == "Error interno del servidor" and r.error is None, r.describe()
        assert 0.2 <= r.elapsed < 10, r.elapsed  # espero ~lock_timeout, no indefinidamente
    after = h.state()
    assert (after.shipments, after.vehicles, after.drivers, after.orders) == (
        before.shipments, before.vehicles, before.drivers, before.orders)
    assert h.events.events == [] and h.notices == []  # ni evento ni aviso a n8n
    assert not h.observer.point_is_free(), "lock_timeout NO limita el tiempo que el retenedor retiene el punto"
    holder.release()
    assert h.observer.point_is_free()
    h.verify_clean()


def test_t3j_two_consecutive_waits_each_below_lock_timeout_do_not_fail(harness, monkeypatch):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    s1 = seeded.shipment_ids[0]
    _limits(monkeypatch, lock_timeout=1000)
    point = h.new_holder("H1").hold_point()
    row = h.new_holder("H2").hold_row("shipments", s1)

    a = h.start("A", s1)
    require_blocked(h, a, point, "POINT_MISSING", "espera del punto")
    time.sleep(0.7)
    point.release()                      # primera espera: ~0.7 s (< 1.0 s)
    require_blocked(h, a, row, "ROW_LOCK_MISSING", "espera de la fila del Shipment")
    time.sleep(0.7)
    row.release()                        # segunda espera: ~0.7 s (< 1.0 s); la suma (1.4 s) supera lock_timeout
    ra = a.result()

    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert ra.elapsed > 1.0, f"la suma de las esperas ({ra.elapsed:.2f}s) debia superar lock_timeout (1.0s)"
    assert not h.state().violations()
    h.verify_clean()


def _hold_point_in_thread(h, body):
    """Retenedor que toma el punto con el MISMO helper de la aplicacion y ejecuta `body(session)`."""
    started, result = threading.Event(), {}

    def run():
        session = Session(h.pg.app_engine)
        try:
            fifo.acquire_queue_point(session)
            started.set()
            body(session, result)
        except DBAPIError as exc:
            result["pgcode"] = getattr(exc.orig, "pgcode", None)
            result["message"] = str(exc.orig)
        finally:
            result["ended"] = time.time()
            try:
                session.rollback()
            finally:
                session.close()

    thread = threading.Thread(target=run, name="cf-holder-thread", daemon=True)
    thread.start()
    assert started.wait(10), "el retenedor no adquirio el punto"
    return thread, result


def test_t3j_statement_timeout_cancels_a_long_statement_and_frees_the_point(harness, monkeypatch):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    _limits(monkeypatch, statement_timeout=500)
    thread, result = _hold_point_in_thread(h, lambda s, r: s.execute(sa.text("SELECT pg_sleep(30)")))

    ra = h.start("A", seeded.shipment_ids[0]).result()  # espera el punto hasta que el retenedor es cancelado
    thread.join(10)

    assert result.get("pgcode") == "57014", result  # query_canceled por statement_timeout
    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert result["ended"] <= time.time() and ra.elapsed < 8
    assert h.observer.point_is_free()
    h.verify_clean()


def test_t3j_idle_in_transaction_timeout_terminates_the_holder_and_frees_the_point(harness, monkeypatch):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    _limits(monkeypatch, idle_in_transaction_timeout=500)
    woke = threading.Event()

    def idle_then_use(session, result):
        time.sleep(6)                    # el cliente se detiene con la transaccion abierta
        woke.set()
        session.execute(sa.text("SELECT 1"))

    thread, result = _hold_point_in_thread(h, idle_then_use)
    ra = h.start("A", seeded.shipment_ids[0]).result()
    assert not woke.is_set(), "la peticion debio terminar antes de que el retenedor inactivo despertara"
    thread.join(15)

    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert ra.elapsed < 5
    # El servidor termina la sesion: el cliente (psycopg2) la ve como conexion cerrada, o con el mensaje
    # FATAL "idle-in-transaction timeout" (pgcode 25P03) segun el momento en que lo recibe.
    message = result.get("message") or ""
    assert "idle-in-transaction" in message or "closed the connection" in message or result.get("pgcode") == "25P03", result
    assert h.observer.point_is_free()
    h.verify_clean()


# ---- (v) numero fijo de sentencias entre la adquisicion del punto y el commit -----------------
ASSIGN_MAX_STATEMENTS = 11  # set_config, advisory, Shipment, cola, Vehicle, Driver, Order, 4 UPDATE
CREATE_MAX_STATEMENTS = 5   # set_config, advisory, created_at, INSERT Order, INSERT Shipment


class _StatementLog:
    """Sentencias de la aplicacion; `window()` = desde el set_config del punto hasta el commit."""

    def __init__(self, engine):
        self.engine, self.log = engine, []
        event.listen(engine, "before_cursor_execute", self._before)
        event.listen(InstrumentedSession, "after_commit", self._commit)

    def _before(self, conn, cursor, statement, parameters, context, executemany):
        self.log.append(statement)

    def _commit(self, session):
        self.log.append("<<COMMIT>>")

    def close(self):
        event.remove(self.engine, "before_cursor_execute", self._before)
        event.remove(InstrumentedSession, "after_commit", self._commit)

    def window(self):
        start = next(i for i, s in enumerate(self.log) if "set_config('lock_timeout'" in s)
        end = self.log.index("<<COMMIT>>", start)
        return self.log[start:end]


def _count(h, fire):
    log = _StatementLog(h.pg.app_engine)
    try:
        fire()
        return len(log.window())
    finally:
        log.close()


def test_t3j_assign_and_create_run_a_fixed_number_of_statements_independent_of_the_data(harness):
    h = harness
    small = h.seed(shipments=1, vehicles=1, drivers=1)
    assign_small = _count(h, lambda: h.start("A", small.shipment_ids[0]).result())
    create_small = _count(h, lambda: h.start_create("C").result())

    big = h.seed(shipments=8, vehicles=8, drivers=8)
    assign_big = _count(h, lambda: h.start("A", big.shipment_ids[0]).result())
    create_big = _count(h, lambda: h.start_create("C").result())

    assert assign_small == assign_big <= ASSIGN_MAX_STATEMENTS, (assign_small, assign_big)
    assert create_small == create_big <= CREATE_MAX_STATEMENTS, (create_small, create_big)
    h.verify_clean()
