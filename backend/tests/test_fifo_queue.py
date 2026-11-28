"""Contrato FIFO estricto (secciones 6, 7 y 14 del master spec) en SQLite / unitarias.

Solo prueban la LOGICA de posicion, de 409, de inconsistencia, de precedencia y de errores, y el
helper del punto de serializacion con una base simulada. SQLite no tiene el bloqueo consultivo ni
el reloj de PostgreSQL: la concurrencia, los limites de tiempo y la generacion de `created_at`
con `clock_timestamp()` se prueban SOLO contra PostgreSQL (tests/pg_concurrency, ver README).
"""
import pathlib
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import event, insert
from sqlalchemy.exc import IntegrityError, OperationalError

import app.fifo as fifo
import app.routers.orders as orders_module
import app.routers.shipments as shipments_module
from app.config import Settings, settings
from app.models import (
    Driver,
    DriverStatus,
    Order,
    OrderPriority,
    OrderStatus,
    Shipment,
    User,
    UserRole,
    Vehicle,
    VehicleStatus,
    VehicleType,
)

_BASE = datetime(2026, 1, 1, 8, 0, 0)  # naive UTC, como las columnas DateTime del modelo
_ORDER_PAYLOAD = {"customer_name": "Empresa XYZ", "origin_address": "Bogota", "destination_address": "Chia"}


# ---------------------------------------------------------------------------
# Constructores de datos
# ---------------------------------------------------------------------------
def make_resources(db, vehicles=1, drivers=1):
    for i in range(vehicles):
        db.add(
            Vehicle(
                plate=f"TST-{i + 1:03d}",
                type=VehicleType.van,
                capacity_kg=1000,
                status=VehicleStatus.available,
                created_at=_BASE + timedelta(seconds=i),
            )
        )
    for i in range(drivers):
        user = User(email=f"conductor{i + 1}@example.com", password_hash="x", role=UserRole.driver)
        db.add(user)
        db.flush()
        db.add(
            Driver(
                user_id=user.id,
                name=f"Conductor {i + 1}",
                status=DriverStatus.available,
                created_at=_BASE + timedelta(seconds=i),
            )
        )
    db.commit()


def make_shipment(db, seconds, *, shipment_id=None, order_id=None, order_status=None, **shipment_fields):
    """Order + Shipment con created_at explicito (_BASE + seconds). Devuelve (shipment_id, order_id)."""
    status_value = shipment_fields.pop("status", OrderStatus.pending)
    order = Order(
        id=order_id or uuid.uuid4(),
        customer_name="Cliente",
        origin_address="A",
        destination_address="B",
        priority=OrderPriority.normal,
        status=order_status or status_value,
        created_at=_BASE + timedelta(seconds=seconds),
    )
    db.add(order)
    db.flush()
    shipment = Shipment(id=shipment_id or uuid.uuid4(), order_id=order.id, status=status_value, **shipment_fields)
    db.add(shipment)
    db.commit()
    return shipment.id, order.id


def snapshot(db):
    db.expire_all()
    return {
        "shipments": {
            s.id: (s.status, s.vehicle_id, s.driver_id, s.assigned_at is not None, s.estimated_delivery is not None)
            for s in db.query(Shipment).all()
        },
        "vehicles": sorted(v.status.value for v in db.query(Vehicle).all()),
        "drivers": sorted(d.status.value for d in db.query(Driver).all()),
        "orders": {o.id: o.status for o in db.query(Order).all()},
    }


@pytest.fixture()
def published(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", fake)
    return fake


@pytest.fixture()
def rollbacks(db_session, monkeypatch):
    """Cuenta las llamadas EXPLICITAS a db.rollback() de los endpoints (no el cierre de la sesion)."""
    calls = []
    original = db_session.rollback

    def counting():
        calls.append(1)
        return original()

    monkeypatch.setattr(db_session, "rollback", counting)
    return calls


def assign(client, headers, shipment_id):
    return client.post(f"/api/shipments/{shipment_id}/assign", headers=headers)


# ---------------------------------------------------------------------------
# Posicion en la cola: 409 y precedencia (seccion 7, orden de resolucion)
# ---------------------------------------------------------------------------
def test_later_shipment_gets_409_and_nothing_changes(client, auth_headers, db_session, published, rollbacks):
    make_resources(db_session, vehicles=2, drivers=2)
    s1, _ = make_shipment(db_session, 1)
    s2, _ = make_shipment(db_session, 2)
    before = snapshot(db_session)

    response = assign(client, auth_headers, s2)

    assert response.status_code == 409
    assert "assignment_created" not in response.json()
    assert snapshot(db_session) == before
    assert before["shipments"][s1][0] == OrderStatus.pending
    published.assert_not_called()
    assert rollbacks, "un 409 debe terminar la transaccion con rollback explicito (libera el punto)"


def test_first_assigned_then_second_assignable_when_resources_for_both(client, auth_headers, db_session, published):
    make_resources(db_session, vehicles=2, drivers=2)
    s1, _ = make_shipment(db_session, 1)
    s2, _ = make_shipment(db_session, 2)

    r1 = assign(client, auth_headers, s1)
    r2 = assign(client, auth_headers, s2)

    assert (r1.status_code, r1.json()["assignment_created"]) == (200, True)
    assert (r2.status_code, r2.json()["assignment_created"]) == (200, True)
    assert [c.args[0] for c in published.call_args_list] == [s1, s2]


def test_second_gets_400_after_first_when_resources_only_for_one_and_stays_pending(
    client, auth_headers, db_session, published
):
    make_resources(db_session, vehicles=1, drivers=1)
    s1, _ = make_shipment(db_session, 1)
    s2, _ = make_shipment(db_session, 2)

    assert assign(client, auth_headers, s1).json()["assignment_created"] is True
    response = assign(client, auth_headers, s2)

    assert response.status_code == 400
    assert "vehiculos" in response.json()["detail"].lower()
    final = snapshot(db_session)
    assert final["shipments"][s2][:3] == (OrderStatus.pending, None, None)
    assert final["vehicles"] == ["in_use"]
    assert published.call_count == 1


@pytest.mark.parametrize("missing", ["vehicles", "drivers"])
def test_409_takes_precedence_over_400_when_there_are_no_resources(
    client, auth_headers, db_session, published, missing
):
    make_resources(db_session, vehicles=0 if missing == "vehicles" else 1, drivers=0 if missing == "drivers" else 1)
    s1, _ = make_shipment(db_session, 1)
    s2, _ = make_shipment(db_session, 2)

    assert assign(client, auth_headers, s2).status_code == 409  # no es el siguiente, aunque no haya recursos
    r1 = assign(client, auth_headers, s1)
    assert r1.status_code == 400  # el primero si recibe la falta de recursos
    assert assign(client, auth_headers, s2).status_code == 409  # S1 sigue pending
    published.assert_not_called()


@pytest.mark.parametrize(
    "terminal", [OrderStatus.assigned, OrderStatus.in_transit, OrderStatus.delivered, OrderStatus.cancelled]
)
def test_idempotence_never_returns_409_even_with_an_older_pending(
    client, auth_headers, db_session, published, rollbacks, terminal
):
    make_resources(db_session, vehicles=1, drivers=1)
    make_shipment(db_session, 1)  # S1 anterior, pending
    s2, _ = make_shipment(db_session, 2, status=terminal)
    before = snapshot(db_session)

    response = assign(client, auth_headers, s2)

    assert response.status_code == 200
    body = response.json()
    assert body["assignment_created"] is False
    assert body["status"] == terminal.value  # nunca "pending" con assignment_created=false
    assert snapshot(db_session) == before
    published.assert_not_called()
    assert rollbacks


def test_404_when_the_shipment_does_not_exist(client, auth_headers, db_session, published, rollbacks):
    make_resources(db_session)
    response = assign(client, auth_headers, uuid.uuid4())
    assert response.status_code == 404
    published.assert_not_called()
    assert rollbacks


def test_cancelling_the_first_makes_the_second_eligible(client, auth_headers, db_session, published):
    make_resources(db_session, vehicles=1, drivers=1)
    s1, o1 = make_shipment(db_session, 1)
    s2, _ = make_shipment(db_session, 2)
    assert assign(client, auth_headers, s2).status_code == 409

    cancel = client.patch(f"/api/orders/{o1}/status", json={"status": "cancelled"}, headers=auth_headers)
    assert cancel.status_code == 200

    response = assign(client, auth_headers, s2)
    assert response.status_code == 200 and response.json()["assignment_created"] is True


def test_tie_on_created_at_is_broken_by_shipment_id(client, auth_headers, db_session, published):
    make_resources(db_session, vehicles=2, drivers=2)
    small, large = uuid.UUID(int=1), uuid.UUID(int=2)
    make_shipment(db_session, 5, shipment_id=large)  # mismo created_at (+5 s), id mayor
    make_shipment(db_session, 5, shipment_id=small)  # mismo created_at (+5 s), id menor

    assert assign(client, auth_headers, large).status_code == 409
    assert assign(client, auth_headers, small).status_code == 200
    assert assign(client, auth_headers, large).status_code == 200


# ---------------------------------------------------------------------------
# Inconsistencia: pending con datos de asignacion (basta uno de los cuatro campos)
# ---------------------------------------------------------------------------
def _anomaly_fields(db, name):
    vehicle = db.query(Vehicle).first()
    driver = db.query(Driver).first()
    now = datetime(2026, 1, 1, 9, 0, 0)
    available = {
        "vehicle_id": {"vehicle_id": vehicle.id},
        "driver_id": {"driver_id": driver.id},
        "assigned_at": {"assigned_at": now},
        "estimated_delivery": {"estimated_delivery": now + timedelta(hours=4)},
    }
    if name == "all":
        merged = {}
        for fields in available.values():
            merged.update(fields)
        return merged
    return available[name]


@pytest.mark.parametrize("name", ["vehicle_id", "driver_id", "assigned_at", "estimated_delivery", "all"])
def test_pending_with_assignment_data_returns_500_and_blocks_the_queue(
    client, auth_headers, db_session, published, rollbacks, name
):
    make_resources(db_session, vehicles=2, drivers=2)
    fields = _anomaly_fields(db_session, name)
    s1, _ = make_shipment(db_session, 1, **fields)
    s2, _ = make_shipment(db_session, 2)
    before = snapshot(db_session)

    response = assign(client, auth_headers, s1)

    assert response.status_code == 500  # nunca 200, aunque sea el siguiente y haya recursos
    assert "assignment_created" not in response.json()
    assert snapshot(db_session) == before
    assert before["shipments"][s1][0] == OrderStatus.pending
    published.assert_not_called()
    assert rollbacks
    # El Shipment inconsistente sigue en la cola: los posteriores reciben 409 (FIFO no se relaja).
    assert assign(client, auth_headers, s2).status_code == 409
    assert snapshot(db_session) == before


def test_anomaly_is_checked_before_the_queue_position(client, auth_headers, db_session, published):
    make_resources(db_session, vehicles=1, drivers=1)
    make_shipment(db_session, 1)  # S1 sano y anterior
    s2, _ = make_shipment(db_session, 2, estimated_delivery=datetime(2026, 1, 1, 12, 0, 0))

    assert assign(client, auth_headers, s2).status_code == 500  # no 409
    published.assert_not_called()


def test_anomaly_is_logged_with_the_id_and_the_non_null_fields(client, auth_headers, db_session, caplog):
    make_resources(db_session)
    fields = _anomaly_fields(db_session, "assigned_at")
    s1, _ = make_shipment(db_session, 1, **fields)
    with caplog.at_level("ERROR", logger="cargoflow.shipments"):
        assert assign(client, auth_headers, s1).status_code == 500
    assert str(s1) in caplog.text and "assigned_at" in caplog.text
    assert "vehicle_id" not in caplog.text and "estimated_delivery" not in caplog.text


# ---------------------------------------------------------------------------
# Orden de GET /api/shipments (la cola que recorre el Cron)
# ---------------------------------------------------------------------------
def test_list_shipments_is_ordered_by_created_at_then_shipment_id(client, auth_headers, db_session):
    a, b, c, d = uuid.UUID(int=4), uuid.UUID(int=3), uuid.UUID(int=2), uuid.UUID(int=1)
    make_shipment(db_session, 3, shipment_id=a)
    make_shipment(db_session, 1, shipment_id=b)
    make_shipment(db_session, 2, shipment_id=c)
    make_shipment(db_session, 2, shipment_id=d)  # empate con c: gana el id menor

    body = client.get("/api/shipments", params={"status": "pending"}, headers=auth_headers).json()

    assert [s["id"] for s in body] == [str(x) for x in (b, d, c, a)]


# ---------------------------------------------------------------------------
# POST /api/orders: created_at lo genera el endpoint (equivalente SQLite)
# ---------------------------------------------------------------------------
def test_order_created_at_is_not_null_and_has_no_default():
    column = Order.__table__.c.created_at
    assert column.nullable is False
    assert column.default is None and column.server_default is None


def test_inserting_an_order_without_created_at_is_rejected(db_session):
    with pytest.raises(IntegrityError):
        db_session.execute(
            insert(Order.__table__).values(
                id=uuid.uuid4(),
                customer_name="x",
                origin_address="a",
                destination_address="b",
                priority=OrderPriority.normal,
                status=OrderStatus.pending,
            )
        )


def test_create_order_sets_created_at_in_the_endpoint_not_in_the_fixture(client, auth_headers, db_session):
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    response = client.post("/api/orders", json=_ORDER_PAYLOAD, headers=auth_headers)
    assert response.status_code == 201
    created = db_session.query(Order).filter(Order.id == uuid.UUID(response.json()["id"])).one().created_at
    assert created >= before - timedelta(seconds=1)  # reloj real, lejos de la base de las fixtures (2026-01-01)
    assert created < datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=1)


def test_create_order_created_at_is_strictly_greater_than_the_existing_max_even_if_in_the_future(
    client, auth_headers, db_session
):
    future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    make_shipment(db_session, 0)
    order = db_session.query(Order).one()
    order.created_at = future
    db_session.commit()

    first = client.post("/api/orders", json=_ORDER_PAYLOAD, headers=auth_headers).json()["id"]
    second = client.post("/api/orders", json=_ORDER_PAYLOAD, headers=auth_headers).json()["id"]

    db_session.expire_all()
    c1 = db_session.query(Order).filter(Order.id == uuid.UUID(first)).one().created_at
    c2 = db_session.query(Order).filter(Order.id == uuid.UUID(second)).one().created_at
    assert c1 == future + timedelta(microseconds=1)  # se encadena detras del maximo existente
    assert c2 == c1 + timedelta(microseconds=1)
    assert c2 > c1 > future


def test_created_orders_enter_the_queue_in_creation_order(client, auth_headers, db_session, published):
    make_resources(db_session, vehicles=2, drivers=2)
    ids = [client.post("/api/orders", json=_ORDER_PAYLOAD, headers=auth_headers).json()["id"] for _ in range(3)]
    shipments = {s["order_id"]: s["id"] for s in client.get("/api/shipments", headers=auth_headers).json()}
    queue = client.get("/api/shipments", params={"status": "pending"}, headers=auth_headers).json()

    assert [s["order_id"] for s in queue] == ids
    assert assign(client, auth_headers, shipments[ids[2]]).status_code == 409
    assert assign(client, auth_headers, shipments[ids[0]]).status_code == 200


# ---------------------------------------------------------------------------
# El punto se adquiere antes de cualquier consulta de Shipment/Order/Vehicle/Driver
# ---------------------------------------------------------------------------
@pytest.fixture()
def sql_log(db_session, monkeypatch):
    log = []
    bind = db_session.get_bind()

    def before(conn, cursor, statement, parameters, context, executemany):
        log.append(statement)

    event.listen(bind, "before_cursor_execute", before)

    def logging_acquire(module):
        original = module.acquire_queue_point

        def wrapper(db):
            log.append("<<ACQUIRE>>")
            return original(db)

        monkeypatch.setattr(module, "acquire_queue_point", wrapper)

    logging_acquire(shipments_module)
    logging_acquire(orders_module)
    try:
        yield log
    finally:
        event.remove(bind, "before_cursor_execute", before)


def _statements_before_the_point(log):
    assert "<<ACQUIRE>>" in log, "la operacion no adquirio el punto de serializacion"
    return [s.lower() for s in log[: log.index("<<ACQUIRE>>")]]


def test_assign_acquires_the_point_before_touching_shipments_orders_vehicles_or_drivers(
    client, auth_headers, db_session, sql_log, published
):
    make_resources(db_session)
    s1, _ = make_shipment(db_session, 1)
    sql_log.clear()

    assert assign(client, auth_headers, s1).status_code == 200

    for statement in _statements_before_the_point(sql_log):
        assert not re.search(r"\b(shipments|orders|vehicles|drivers)\b", statement), statement


def test_create_order_acquires_the_point_before_any_insert_or_max_query(client, auth_headers, db_session, sql_log):
    sql_log.clear()

    assert client.post("/api/orders", json=_ORDER_PAYLOAD, headers=auth_headers).status_code == 201

    for statement in _statements_before_the_point(sql_log):
        assert not re.search(r"\b(shipments|orders)\b", statement), statement


# ---------------------------------------------------------------------------
# Los fallos del punto (limite agotado, sesion terminada, configuracion) son un 500 observable
# ---------------------------------------------------------------------------
class _PgError(Exception):
    def __init__(self, pgcode):
        super().__init__(pgcode)
        self.pgcode = pgcode


@pytest.mark.parametrize("failure", [
    OperationalError("SELECT pg_advisory_xact_lock(1)", {}, _PgError("55P03")),   # lock_timeout
    OperationalError("SELECT pg_sleep(9)", {}, _PgError("57014")),                # statement_timeout
    OperationalError("SELECT 1", {}, _PgError("25P03")),                          # idle_in_transaction
    fifo.FifoConfigError("falta FIFO_LOCK_TIMEOUT_MS"),
])
def test_assign_turns_point_failures_into_500_without_changes_or_events(
    client, auth_headers, db_session, published, rollbacks, monkeypatch, failure
):
    make_resources(db_session)
    s1, _ = make_shipment(db_session, 1)
    before = snapshot(db_session)

    def failing(db):
        raise failure

    monkeypatch.setattr(shipments_module, "acquire_queue_point", failing)
    response = assign(client, auth_headers, s1)

    assert response.status_code == 500
    assert response.json() == {"detail": fifo.FIFO_INTERNAL_ERROR_DETAIL}
    assert snapshot(db_session) == before
    published.assert_not_called()
    assert rollbacks


def test_create_order_turns_point_failures_into_500_without_order_or_notice(
    client, auth_headers, db_session, rollbacks, monkeypatch
):
    notify = MagicMock()
    monkeypatch.setattr(orders_module, "notify_order_created", notify)

    def failing(db):
        raise OperationalError("SELECT pg_advisory_xact_lock(1)", {}, _PgError("55P03"))

    monkeypatch.setattr(orders_module, "acquire_queue_point", failing)
    response = client.post("/api/orders", json=_ORDER_PAYLOAD, headers=auth_headers)

    assert response.status_code == 500
    db_session.expire_all()
    assert db_session.query(Order).count() == 0 and db_session.query(Shipment).count() == 0
    notify.assert_not_called()
    assert rollbacks


def test_http_errors_are_not_swallowed_by_the_failure_mapping(client, auth_headers, db_session):
    make_resources(db_session)
    assert assign(client, auth_headers, uuid.uuid4()).status_code == 404  # no se convierte en 500


# ---------------------------------------------------------------------------
# Helper app/fifo.py con una base PostgreSQL simulada (sin base de datos real)
# ---------------------------------------------------------------------------
class FakeDb:
    def __init__(self, dialect="postgresql", scalar=None):
        self.calls = []
        self.rollbacks = 0
        self._bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect))
        self._scalar = scalar

    def get_bind(self):
        return self._bind

    def execute(self, statement, params=None):
        self.calls.append((str(statement), params))
        return SimpleNamespace(scalar_one=lambda: self._scalar)

    def rollback(self):
        self.rollbacks += 1


@pytest.fixture()
def fifo_limits_configured(monkeypatch):
    monkeypatch.setattr(settings, "fifo_lock_timeout_ms", 300)
    monkeypatch.setattr(settings, "fifo_statement_timeout_ms", 1500)
    monkeypatch.setattr(settings, "fifo_idle_in_transaction_timeout_ms", 800)


def test_there_are_no_default_values_for_the_fifo_limits():
    for attr in ("fifo_lock_timeout_ms", "fifo_statement_timeout_ms", "fifo_idle_in_transaction_timeout_ms"):
        assert Settings.model_fields[attr].default is None, attr


def test_acquire_is_a_no_op_outside_postgresql_even_without_limits(monkeypatch):
    for attr in ("fifo_lock_timeout_ms", "fifo_statement_timeout_ms", "fifo_idle_in_transaction_timeout_ms"):
        monkeypatch.setattr(settings, attr, None)
    db = FakeDb(dialect="sqlite")
    fifo.acquire_queue_point(db)
    assert db.calls == []


def test_acquire_sets_the_limits_first_and_then_takes_the_point_in_exactly_two_statements(fifo_limits_configured):
    db = FakeDb()
    fifo.acquire_queue_point(db)

    assert len(db.calls) == 2  # N = 2 sentencias para la cota de duracion
    limits_sql, limits_params = db.calls[0]
    assert limits_sql.count("set_config(") == 3 and ", true)" in limits_sql  # is_local = true
    for name in ("lock_timeout", "statement_timeout", "idle_in_transaction_session_timeout"):
        assert f"set_config('{name}'" in limits_sql
    assert limits_params == {"lock_timeout": "300ms", "statement_timeout": "1500ms", "idle_timeout": "800ms"}
    lock_sql, lock_params = db.calls[1]
    assert "pg_advisory_xact_lock" in lock_sql and "pg_advisory_lock(" not in lock_sql
    assert lock_params == {"key": fifo.FIFO_QUEUE_LOCK_KEY}


@pytest.mark.parametrize("bad", [None, 0, -5, True, "300"])
@pytest.mark.parametrize("attr", ["fifo_lock_timeout_ms", "fifo_statement_timeout_ms", "fifo_idle_in_transaction_timeout_ms"])
def test_a_missing_or_invalid_limit_fails_closed_before_any_statement(fifo_limits_configured, monkeypatch, attr, bad):
    monkeypatch.setattr(settings, attr, bad)
    db = FakeDb()
    with pytest.raises(fifo.FifoConfigError) as excinfo:
        fifo.acquire_queue_point(db)
    assert attr.upper() in str(excinfo.value)
    assert db.calls == []  # nunca se toma el punto "sin limite"


def test_the_advisory_key_is_a_bigint_and_only_the_fifo_module_uses_advisory_locks():
    assert 0 < fifo.FIFO_QUEUE_LOCK_KEY < 2**63
    app_dir = pathlib.Path(fifo.__file__).parent
    users = [p.name for p in app_dir.rglob("*.py") if "advisory" in p.read_text(encoding="utf-8").lower()]
    assert users == ["fifo.py"]


def test_postgresql_created_at_statement_uses_clock_timestamp_in_explicit_utc_and_max_plus_one_microsecond():
    now = datetime(2026, 6, 1, 12, 0, 0, 123456)
    db = FakeDb(scalar=now)
    assert fifo.next_order_created_at(db) == now
    sql = db.calls[0][0].lower()
    assert "clock_timestamp()" in sql and "at time zone 'utc'" in sql
    assert "greatest(" in sql and "max(created_at)" in sql and "interval '1 microsecond'" in sql
    assert "now()" not in sql and "current_timestamp" not in sql  # inicio de la transaccion: prohibido
    assert len(db.calls) == 1


def test_to_internal_error_rolls_back_and_survives_a_dead_session(caplog):
    db = FakeDb()
    error = OperationalError("SELECT 1", {}, _PgError("25P03"))
    http_error = fifo.to_internal_error(db, error, "op")
    assert isinstance(http_error, HTTPException) and http_error.status_code == 500
    assert http_error.detail == fifo.FIFO_INTERNAL_ERROR_DETAIL and db.rollbacks == 1

    class DeadSession(FakeDb):
        def rollback(self):
            raise RuntimeError("sesion terminada por PostgreSQL")

    assert fifo.to_internal_error(DeadSession(), error, "op").status_code == 500
