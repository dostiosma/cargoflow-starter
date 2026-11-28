"""T3-H -- generacion de orders.created_at dentro del punto de serializacion (PostgreSQL real).

created_at lo fija FastAPI DESPUES de adquirir el punto, con el reloj de PostgreSQL en el momento de
la sentencia (clock_timestamp(), no now(): el inicio de la transaccion es anterior a la espera del
punto), en UTC explicito (la columna es `timestamp without time zone`: sin depender del TimeZone de
la sesion) y como GREATEST(reloj, MAX(created_at) + 1 microsegundo), asi que es estrictamente mayor
que el maximo existente aunque sea una fecha futura.

Codigos de deteccion:
  POINT_MISSING                    crear un pedido no espero a quien retenia el punto (M5).
  CREATED_AT_NOT_STATEMENT_CLOCK   created_at anterior al instante en que se adquirio el punto (M6: now()).
  CREATED_AT_BEFORE_POINT          created_at calculado antes de adquirir el punto (M7).
"""
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import app.fifo as fifo

from .fifo_checks import require_acquired, require_blocked
from .harness import detect_fail

pytestmark = pytest.mark.pg_concurrency

_INSERT_ORDER = sa.text(
    "INSERT INTO orders (id, customer_name, origin_address, destination_address, priority, status, created_at) "
    "VALUES (:id, 'x', 'a', 'b', 'normal', 'pending', :created_at)"
)


def _utc_clock(engine):
    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT clock_timestamp() AT TIME ZONE 'UTC'")).scalar_one()


def test_t3h_gated_created_at_is_the_statement_clock_not_the_transaction_start(harness):
    h = harness
    h.seed(shipments=1, vehicles=0, drivers=0)
    engine = h.pg.app_engine
    s1, s2 = Session(engine), Session(engine)
    try:
        s1.execute(sa.text("SELECT 1"))  # empieza la transaccion de s1: now() queda fijado AQUI
        time.sleep(0.3)
        fifo.acquire_queue_point(s2)     # s2 empieza DESPUES pero adquiere el punto primero
        c2 = fifo.next_order_created_at(s2)
        s2.execute(_INSERT_ORDER, {"id": str(uuid.uuid4()), "created_at": c2})
        s2.commit()
        before = _utc_clock(h.pg.observer_engine)
        fifo.acquire_queue_point(s1)     # s1 empezo antes pero adquiere el punto despues
        c1 = fifo.next_order_created_at(s1)
        s1.rollback()
    finally:
        s1.close()
        s2.close()

    assert c1 > c2, (c1, c2)
    if c1 < before:
        detect_fail(
            "CREATED_AT_NOT_STATEMENT_CLOCK",
            f"created_at={c1} es anterior al instante de adquisicion del punto ({before}): usa el inicio de la transaccion",
        )
    h.verify_clean()


def test_t3h_gated_created_at_is_explicit_utc_with_a_non_utc_session(harness):
    h = harness
    h.seed(shipments=1, vehicles=0, drivers=0)
    before = _utc_clock(h.pg.observer_engine)  # antes de abrir la transaccion: independiente de now() vs clock_timestamp()
    s = Session(h.pg.app_engine)
    try:
        s.execute(sa.text("SET LOCAL TIME ZONE 'America/Bogota'"))
        fifo.acquire_queue_point(s)
        created = fifo.next_order_created_at(s)
        after = _utc_clock(h.pg.observer_engine)
        s.rollback()
    finally:
        s.close()
    assert before <= created <= after, (before, created, after)  # nunca desplazado por el TimeZone de la sesion
    h.verify_clean()


def test_t3h_gated_a_creation_waits_for_the_point_and_chains_after_a_future_max(harness):
    h = harness
    h.seed(shipments=1, vehicles=0, drivers=0)
    future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    holder = h.new_holder("H").hold_point()  # otra creacion en curso, con el punto y sin confirmar
    holder.conn.execute(_INSERT_ORDER, {"id": str(uuid.uuid4()), "created_at": future})

    c = h.start_create("C")
    require_blocked(h, c, holder, "POINT_MISSING", "POST /api/orders sin punto de serializacion")
    assert h.notices == []
    holder.release(commit=True)
    rc = c.result()

    assert rc.status == 201, rc.describe()
    created = dict(h.observer.order_created_at())[rc.body["id"]]
    if created < future + timedelta(microseconds=1):
        detect_fail(
            "CREATED_AT_BEFORE_POINT",
            f"created_at={created} no es mayor que el maximo confirmado mientras esperaba el punto ({future}): se calculo antes de adquirirlo",
        )
    assert created == future + timedelta(microseconds=1)  # se encadena detras del maximo, aunque sea futuro
    assert len(h.notices) == 1 and h.notices[0][0] == rc.body["id"]
    h.verify_clean()


def test_t3h_gated_assignments_wait_for_an_uncommitted_creation_and_the_new_shipment_goes_last(harness):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    s1 = seeded.shipment_ids[0]
    c1 = h.start_create("C1", hold=True)  # crea el pedido y queda retenida antes del commit, con el punto
    h.wait_gate(c1)
    require_acquired(h, ["C1"], "POINT_MISSING", "POST /api/orders sin punto de serializacion")
    assert h.notices == []

    a = h.start("A", s1)
    require_blocked(h, a, c1, "POINT_MISSING", "assign sin punto de serializacion")
    h.release(c1)
    rc, ra = c1.result(), a.result()

    assert rc.status == 201 and (ra.status, ra.created) == (200, True), (rc.describe(), ra.describe())
    assert h.acquisitions == ["C1", "A"]
    ordered = [oid for oid, _ in h.observer.order_created_at()]
    assert ordered[-1] == rc.body["id"], "el pedido nuevo debe quedar detras de los pendientes anteriores"
    assert len(h.notices) == 1 and h.notices[0][0] == rc.body["id"]
    h.verify_clean()


def test_t3h_race_concurrent_creations_get_monotonic_created_at_in_acquisition_order(harness):
    h = harness
    h.seed(shipments=1, vehicles=0, drivers=0)
    barrier = threading.Barrier(6)
    handles = [h.start_create(f"C{i}", barrier=barrier) for i in range(6)]
    results = {handle.label: handle.result() for handle in handles}

    assert all(r.status == 201 for r in results.values()), [r.describe() for r in results.values()]
    assert sorted(h.acquisitions) == sorted(results), h.acquisitions
    created = dict(h.observer.order_created_at())
    series = [created[results[label].body["id"]] for label in h.acquisitions]
    assert all(b > a for a, b in zip(series, series[1:])), series  # estrictamente creciente en orden de adquisicion
    assert len({c for c in created.values()}) == len(created)
    assert len(h.notices) == 6
    h.verify_clean()
