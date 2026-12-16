"""Columnas de fecha del modelo y UtcDateTime (spec, seccion 6, «Convencion temporal»).

* Guarda de metadatos: TODA columna DateTime del modelo debe usar UtcDateTime. Se inspecciona el
  `impl` interno de los tipos decorados, de modo que una columna futura declarada con DateTime, con
  otro TypeDecorator que envuelva a DateTime o con DateTime(timezone=True) hace fallar la prueba.
* Regresion ORM/API sobre SQLite: lo que escriben los endpoints y los defaults queda como UTC sin
  zona, tambien cuando el reloj de la aplicacion produce un valor con zona distinta de UTC, y lo
  que devuelve la API es ese instante UTC con sufijo `Z` (spec, secciones 6, 7 y 14; la prueba
  completa del contrato de serializacion esta en test_utc_serialization.py).

SQLite complementa, no sustituye, a T3-K (PostgreSQL desechable, pg_concurrency).
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Column, DateTime, Integer, MetaData, Table
from sqlalchemy.dialects.postgresql import TIMESTAMP as PGTIMESTAMP
from sqlalchemy.types import TypeDecorator

import app.routers.shipments as shipments_module
import app.shipment_lifecycle as lifecycle_module
from app import db_types
from app.database import Base
from app.db_types import GUID
from app.models import (
    Driver, DriverStatus, Order, OrderPriority, OrderStatus, Shipment, User, UserRole, Vehicle,
    VehicleStatus, VehicleType,
)

UTC = timezone.utc
MINUS_5 = timezone(timedelta(hours=-5), "COT")
INSTANT = datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=UTC)
DELIVERED = datetime(2026, 1, 15, 18, 30, 0, 654321, tzinfo=UTC)
EXPECTED_DATE_COLUMNS = {
    "users.created_at",
    "vehicles.created_at",
    "drivers.created_at",
    "orders.created_at",
    "shipments.assigned_at",
    "shipments.estimated_delivery",
    "shipments.actual_delivery",
}


# --------------------------------------------------------------------------------------------
# Guarda de metadatos
# --------------------------------------------------------------------------------------------
def inner_datetime(column_type):
    """DateTime interno de un tipo, atravesando TypeDecorator anidados; None si no es de fecha."""
    current = column_type
    while isinstance(current, TypeDecorator):
        current = current.impl
    return current if isinstance(current, DateTime) else None


def datetime_column_names(metadata):
    return {
        f"{table.name}.{column.name}"
        for table in metadata.sorted_tables
        for column in table.columns
        if inner_datetime(column.type) is not None
    }


def datetime_columns_not_using_utc_datetime(metadata):
    """Columnas DateTime (incluidas las ocultas tras un TypeDecorator) que no usan UtcDateTime,
    o que lo usan con una zona."""
    problems = []
    for table in metadata.sorted_tables:
        for column in table.columns:
            inner = inner_datetime(column.type)
            if inner is None:
                continue
            if not isinstance(column.type, db_types.UtcDateTime):
                problems.append(f"{table.name}.{column.name}: {column.type!r}")
            elif inner.timezone:
                problems.append(f"{table.name}.{column.name}: UtcDateTime con zona ({inner!r})")
    return problems


def test_every_datetime_column_of_the_model_uses_utc_datetime():
    assert datetime_columns_not_using_utc_datetime(Base.metadata) == []


def test_the_guard_sees_the_seven_known_date_columns():
    # la guarda no puede ser vacua: debe detectar, al menos, las columnas de fecha conocidas
    assert EXPECTED_DATE_COLUMNS <= datetime_column_names(Base.metadata)


def test_the_guard_detects_plain_wrapped_and_zoned_datetime_columns():
    class Wrapped(TypeDecorator):
        impl = DateTime
        cache_ok = True

    class DoubleWrapped(TypeDecorator):
        impl = Wrapped
        cache_ok = True

    metadata = MetaData()
    Table(
        "probe", metadata,
        Column("id", Integer, primary_key=True),
        Column("plain", DateTime),
        Column("zoned", DateTime(timezone=True)),
        Column("pg_timestamp", PGTIMESTAMP),
        Column("wrapped", Wrapped()),
        Column("double_wrapped", DoubleWrapped()),
        Column("good", db_types.UtcDateTime()),
        Column("uuid", GUID()),
        Column("text", sa.String),
    )
    names = {problem.split(":")[0] for problem in datetime_columns_not_using_utc_datetime(metadata)}
    assert names == {"probe.plain", "probe.zoned", "probe.pg_timestamp", "probe.wrapped", "probe.double_wrapped"}
    assert datetime_column_names(metadata) == {
        "probe.plain", "probe.zoned", "probe.pg_timestamp", "probe.wrapped", "probe.double_wrapped", "probe.good",
    }


def test_orders_created_at_keeps_its_contract():
    column = Order.__table__.c.created_at
    assert column.nullable is False
    assert column.default is None and column.server_default is None


# --------------------------------------------------------------------------------------------
# Regresion ORM (SQLite)
# --------------------------------------------------------------------------------------------
def test_python_defaults_of_users_vehicles_and_drivers_are_stored_as_utc_without_zone(db_session):
    before = datetime.now(UTC).replace(tzinfo=None)
    user = User(email="t@example.com", password_hash="x", role=UserRole.driver)
    vehicle = Vehicle(plate="UTC-001", type=VehicleType.van, capacity_kg=1000, status=VehicleStatus.available)
    db_session.add_all([user, vehicle])
    db_session.commit()
    driver = Driver(user_id=user.id, name="D", status=DriverStatus.available)
    db_session.add(driver)
    db_session.commit()
    after = datetime.now(UTC).replace(tzinfo=None)
    for obj in (user, vehicle, driver):
        db_session.refresh(obj)
        assert obj.created_at.tzinfo is None
        assert before <= obj.created_at <= after


def test_explicit_aware_values_of_another_zone_are_converted_for_every_date_column(db_session):
    """Un valor con zona distinta de UTC se convierte a UTC antes de guardarse, en las 7 columnas."""
    local = lambda utc_value: utc_value.astimezone(MINUS_5)   # mismo instante, expresado en -05:00
    user = User(email="z@example.com", password_hash="x", role=UserRole.driver, created_at=local(INSTANT))
    vehicle = Vehicle(plate="UTC-002", type=VehicleType.van, capacity_kg=1000, status=VehicleStatus.available,
                      created_at=local(INSTANT))
    db_session.add_all([user, vehicle])
    db_session.commit()
    driver = Driver(user_id=user.id, name="Z", status=DriverStatus.available, created_at=local(INSTANT))
    order = Order(customer_name="C", origin_address="A", destination_address="B", priority=OrderPriority.normal,
                  created_at=local(INSTANT))
    db_session.add_all([driver, order])
    db_session.commit()
    shipment = Shipment(
        order_id=order.id, status=OrderStatus.delivered,
        assigned_at=local(INSTANT), estimated_delivery=local(INSTANT + timedelta(hours=4)),
        actual_delivery=local(DELIVERED),
    )
    db_session.add(shipment)
    db_session.commit()
    for obj in (user, vehicle, driver, order, shipment):
        db_session.refresh(obj)

    naive = lambda utc_value: utc_value.replace(tzinfo=None)
    assert user.created_at == naive(INSTANT)
    assert vehicle.created_at == naive(INSTANT)
    assert driver.created_at == naive(INSTANT)
    assert order.created_at == naive(INSTANT)
    assert shipment.assigned_at == naive(INSTANT)
    assert shipment.estimated_delivery == naive(INSTANT + timedelta(hours=4))
    assert shipment.actual_delivery == naive(DELIVERED)


def test_naive_values_are_kept_as_utc(db_session):
    order = Order(customer_name="C", origin_address="A", destination_address="B", priority=OrderPriority.normal,
                  created_at=datetime(2026, 1, 15, 15, 0, 0, 123456))
    db_session.add(order)
    db_session.commit()
    shipment = Shipment(order_id=order.id, status=OrderStatus.pending, assigned_at=datetime(2026, 1, 15, 9, 0, 0))
    db_session.add(shipment)
    db_session.commit()
    for obj in (order, shipment):
        db_session.refresh(obj)
    assert order.created_at == datetime(2026, 1, 15, 15, 0, 0, 123456)
    assert shipment.assigned_at == datetime(2026, 1, 15, 9, 0, 0)


# --------------------------------------------------------------------------------------------
# Regresion de endpoints (SQLite): reloj de la aplicacion con zona distinta de UTC
# --------------------------------------------------------------------------------------------
def clock_returning(instant):
    """Sustituto de `datetime` cuyo now() devuelve siempre `instant` (aware, en la zona que traiga)."""

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant

    return FixedDatetime


def as_utc(text):
    """Texto de fecha de la API interpretado como instante UTC.

    Contrato (spec, secciones 6 y 7): el texto SIEMPRE lleva el sufijo `Z`; un texto sin designador
    ya no es una respuesta valida de la API y hace fallar la prueba.
    """
    assert text.endswith("Z"), f"la API debe devolver el instante UTC con sufijo Z: {text!r}"
    return datetime.fromisoformat(text).astimezone(UTC)


def test_assign_and_terminal_state_store_utc_even_if_the_clock_returns_another_zone(
    client, auth_headers, db_session, monkeypatch
):
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", MagicMock())
    monkeypatch.setattr(shipments_module, "datetime", clock_returning(INSTANT.astimezone(MINUS_5)))
    monkeypatch.setattr(lifecycle_module, "datetime", clock_returning(DELIVERED.astimezone(MINUS_5)))

    user = User(email=f"{uuid4()}@example.com", password_hash="x", role=UserRole.driver)
    db_session.add(user)
    db_session.commit()
    vehicle = Vehicle(plate="UTC-003", type=VehicleType.van, capacity_kg=1000, status=VehicleStatus.available)
    driver = Driver(user_id=user.id, name="Carlos", status=DriverStatus.available)
    order = Order(customer_name="C", origin_address="A", destination_address="B", priority=OrderPriority.normal)
    db_session.add_all([vehicle, driver, order])
    db_session.commit()
    shipment = Shipment(order_id=order.id, status=OrderStatus.pending)
    db_session.add(shipment)
    db_session.commit()

    assert client.post(f"/api/shipments/{shipment.id}/assign", headers=auth_headers).status_code == 200
    for status in ("in_transit", "delivered"):
        response = client.patch(f"/api/shipments/{shipment.id}/status", json={"status": status}, headers=auth_headers)
        assert response.status_code == 200

    db_session.refresh(shipment)
    assert shipment.assigned_at == INSTANT.replace(tzinfo=None)
    assert shipment.estimated_delivery == (INSTANT + timedelta(hours=4)).replace(tzinfo=None)
    assert shipment.actual_delivery == DELIVERED.replace(tzinfo=None)

    # lo que devuelve la API es lo almacenado, expresado como instante UTC con sufijo Z
    listing = client.get("/api/shipments?status=delivered", headers=auth_headers)
    assert listing.status_code == 200
    item = next(row for row in listing.json() if row["id"] == str(shipment.id))
    assert as_utc(item["assigned_at"]) == INSTANT
    assert as_utc(item["estimated_delivery"]) == INSTANT + timedelta(hours=4)
    assert as_utc(item["actual_delivery"]) == DELIVERED
    # texto exacto del contrato, con los seis digitos de microsegundos
    assert item["assigned_at"] == "2026-01-15T15:00:00.123456Z"
    assert item["estimated_delivery"] == "2026-01-15T19:00:00.123456Z"
    assert item["actual_delivery"] == "2026-01-15T18:30:00.654321Z"
