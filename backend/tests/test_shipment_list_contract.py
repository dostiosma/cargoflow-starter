"""Contrato de respuesta de GET /api/shipments (master spec, seccion 7, «GET /api/shipments — respuesta»).

Alcance de este archivo: SOLO la forma de la respuesta del listado (ShipmentListOut), su orden y su
filtro, y la regresion de las demas rutas de shipments. No cubre autenticacion de n8n ni
restricciones de driver (bloque aparte), ni la convencion temporal UTC contra PostgreSQL (seccion 6
y seccion 14): aqui solo se comprueba, en SQLite, que el valor devuelto interpretado como UTC es el
almacenado y que el listado no define un formato de fecha propio. El contrato de serializacion UTC
explicita (instante UTC con sufijo `Z`, secciones 6, 7 y 14) se prueba en test_utc_serialization.py.
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel
from sqlalchemy import event

import app.routers.shipments as shipments_module
from app.config import settings
from app.models import (
    Driver, DriverStatus, Order, OrderPriority, OrderStatus, Shipment, User, UserRole, Vehicle,
    VehicleStatus, VehicleType,
)
from app.schemas import ShipmentListOut, ShipmentOut
from app.utc_serialization import UtcTimestamp

# Contrato fijado de forma literal (no derivado de los esquemas) para que un cambio accidental de
# ShipmentOut o de ShipmentListOut rompa la prueba.
SHIPMENT_OUT_KEYS = {
    "id", "order_id", "vehicle_id", "driver_id", "estimated_delivery", "actual_delivery",
    "status", "delay_risk_score",
}
LIST_ONLY_KEYS = {"assigned_at", "priority"}
SHIPMENT_LIST_OUT_KEYS = SHIPMENT_OUT_KEYS | LIST_ONLY_KEYS

BASE = datetime(2026, 3, 15, 8, 0, 0)  # naive: las columnas son `timestamp without time zone`


# --------------------------------------------------------------------------- helpers

def _seed(
    db_session,
    status_value=OrderStatus.pending,
    priority=OrderPriority.normal,
    created_at=None,
    shipment_id=None,
    assigned_at=None,
    estimated_delivery=None,
    actual_delivery=None,
    delay_risk_score=None,
    resources=None,
):
    """Crea Order + Shipment (1 Order = 1 Shipment). `resources` es (vehicle, driver) o None."""
    order = Order(
        id=uuid.uuid4(),
        customer_name="Cliente Contrato",
        origin_address="A",
        destination_address="B",
        priority=priority,
        status=status_value,
        created_at=created_at,  # None: la fixture autouse de conftest fija uno creciente
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    vehicle, driver = resources if resources else (None, None)
    shipment = Shipment(
        id=shipment_id or uuid.uuid4(),
        order_id=order.id,
        vehicle_id=vehicle.id if vehicle else None,
        driver_id=driver.id if driver else None,
        status=status_value,
        assigned_at=assigned_at,
        estimated_delivery=estimated_delivery,
        actual_delivery=actual_delivery,
        delay_risk_score=delay_risk_score,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return shipment


def _make_resources(db_session, available=False):
    """Vehiculo + conductor. `available=True` los deja libres para que /assign pueda tomarlos."""
    user = User(email=f"conductor-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", role=UserRole.driver)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    vehicle = Vehicle(
        plate="CTR-001", type=VehicleType.van, capacity_kg=1000,
        status=VehicleStatus.available if available else VehicleStatus.in_use,
    )
    driver = Driver(
        user_id=user.id, name="Conductor Contrato",
        status=DriverStatus.available if available else DriverStatus.busy,
    )
    db_session.add_all([vehicle, driver])
    db_session.commit()
    db_session.refresh(vehicle)
    db_session.refresh(driver)
    return vehicle, driver


def _as_utc(text):
    """Interpreta un texto de fecha de la API como UTC, lleve o no designador de zona."""
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _stored_as_utc(value):
    """Valor almacenado (UTC sin zona) como instante UTC."""
    return value.replace(tzinfo=timezone.utc)


def _get_list(client, auth_headers, **params):
    response = client.get("/api/shipments", params=params or None, headers=auth_headers)
    assert response.status_code == 200
    return response.json()


@pytest.fixture()
def n8n_headers(monkeypatch):
    api_key = "test-n8n-service-key"
    monkeypatch.setattr(settings, "n8n_api_key", api_key)
    return {"X-N8N-API-Key": api_key}


@pytest.fixture()
def publish_mocks(monkeypatch):
    """Los publishers del router no tocan Redis real."""
    monkeypatch.setattr(shipments_module, "publish_shipment_risk_alert", MagicMock())
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", MagicMock())


# ------------------------------------------------- 1. esquema y tipo de la respuesta

def test_schema_fields_are_shipment_out_plus_two_required_fields():
    assert set(ShipmentOut.model_fields) == SHIPMENT_OUT_KEYS  # ShipmentOut intacto
    assert set(ShipmentListOut.model_fields) == SHIPMENT_LIST_OUT_KEYS
    # Los ocho campos de ShipmentOut se conservan con el mismo nombre, tipo y default
    for name in SHIPMENT_OUT_KEYS:
        original, listed = ShipmentOut.model_fields[name], ShipmentListOut.model_fields[name]
        assert listed.annotation == original.annotation, name
        assert listed.is_required() == original.is_required(), name
        assert listed.default == original.default, name
    # assigned_at: `datetime | None` SIN default (la clave debe estar siempre presente, aunque sea null);
    # el `datetime` es ahora `UtcTimestamp` (datetime con serializacion UTC explicita, secciones 6 y 7)
    assigned_at = ShipmentListOut.model_fields["assigned_at"]
    assert assigned_at.is_required()
    assert assigned_at.annotation == UtcTimestamp | None
    # priority sale de Order.priority con el tipo ya existente del proyecto
    priority = ShipmentListOut.model_fields["priority"]
    assert priority.is_required()
    assert priority.annotation is OrderPriority


def test_shipment_list_out_is_independent_of_shipment_out():
    # Seccion 7: esquema propio, independiente de ShipmentOut (sin herencia en ninguna direccion)
    assert not issubclass(ShipmentListOut, ShipmentOut)
    assert not issubclass(ShipmentOut, ShipmentListOut)
    assert ShipmentOut not in ShipmentListOut.__mro__
    assert ShipmentListOut.__bases__ == (BaseModel,)
    assert ShipmentOut.__bases__ == (BaseModel,)  # y ShipmentOut sigue como estaba


# backend/app/main.py registra shipments.router dos veces (preexistente, fuera de este bloque): FastAPI
# avisa de operation ids duplicados al generar el OpenAPI. El aviso no afecta a lo que se comprueba.
@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_openapi_declares_list_of_shipment_list_out_and_keeps_other_routes(client):
    paths = client.get("/openapi.json").json()["paths"]

    def ok_schema(path, method):
        return paths[path][method]["responses"]["200"]["content"]["application/json"]["schema"]

    listing = ok_schema("/api/shipments", "get")
    assert listing["type"] == "array"
    assert listing["items"]["$ref"].endswith("/ShipmentListOut")

    for path, method in (
        ("/api/shipments/{shipment_id}", "get"),
        ("/api/shipments/{shipment_id}/status", "patch"),
        ("/api/shipments/{shipment_id}/risk", "patch"),
    ):
        assert ok_schema(path, method)["$ref"].endswith("/ShipmentOut"), (path, method)

    # assign y la ruta del conductor tienen esquemas propios y no cambian
    assert ok_schema("/api/shipments/{shipment_id}/assign", "post")["$ref"].endswith("/ShipmentAssignResponse")
    assert ok_schema("/api/drivers/{driver_id}/shipments", "get")["items"]["$ref"].endswith("/DriverRouteShipmentOut")


# ------------------------------------------------------------ 2. campos exactos

def test_every_item_has_exactly_the_contract_keys_in_every_status(client, auth_headers, db_session):
    for status_value in OrderStatus:
        _seed(db_session, status_value)

    body = _get_list(client, auth_headers)

    assert len(body) == len(OrderStatus)
    for item in body:
        # Claves exactas: las 8 de ShipmentOut + assigned_at + priority; ningun otro campo del Order
        assert set(item) == SHIPMENT_LIST_OUT_KEYS


def test_list_conserves_shipment_out_fields_and_values(client, auth_headers, db_session):
    resources = _make_resources(db_session)
    shipment = _seed(
        db_session,
        OrderStatus.delivered,
        priority=OrderPriority.high,
        assigned_at=BASE,
        estimated_delivery=BASE + timedelta(hours=4),
        actual_delivery=BASE + timedelta(hours=3, minutes=20),
        delay_risk_score=0.35,
        resources=resources,
    )

    item = _get_list(client, auth_headers)[0]
    detail = client.get(f"/api/shipments/{shipment.id}", headers=auth_headers).json()

    # Los campos de ShipmentOut valen lo mismo, con el mismo texto (fechas incluidas), que en el detalle
    assert set(detail) == SHIPMENT_OUT_KEYS
    for key in SHIPMENT_OUT_KEYS:
        assert item[key] == detail[key], key
    assert item["id"] == str(shipment.id)
    assert item["order_id"] == str(shipment.order_id)
    assert item["vehicle_id"] == str(resources[0].id)
    assert item["driver_id"] == str(resources[1].id)
    assert item["status"] == "delivered"
    assert item["delay_risk_score"] == 0.35


# ----------------------------------------------------- 3. assigned_at y estimated_delivery

def test_pending_shipment_has_assigned_at_key_with_null_value(client, auth_headers, db_session):
    _seed(db_session, OrderStatus.pending)

    item = _get_list(client, auth_headers)[0]

    assert "assigned_at" in item and item["assigned_at"] is None
    assert "estimated_delivery" in item and item["estimated_delivery"] is None
    assert item["vehicle_id"] is None and item["driver_id"] is None


def test_assigned_at_comes_from_shipment_and_estimated_delivery_is_kept(client, auth_headers, db_session):
    assigned_at = datetime(2026, 3, 15, 13, 45, 30)
    estimated = assigned_at + timedelta(hours=4)
    shipment = _seed(
        db_session, OrderStatus.in_transit, assigned_at=assigned_at, estimated_delivery=estimated,
        resources=_make_resources(db_session),
    )

    item = _get_list(client, auth_headers)[0]

    db_session.refresh(shipment)
    # Con una fecha almacenada conocida, el valor devuelto interpretado como UTC es el almacenado,
    # sin desplazamiento de zona
    assert _as_utc(item["assigned_at"]) == _stored_as_utc(shipment.assigned_at) == _stored_as_utc(assigned_at)
    assert _as_utc(item["estimated_delivery"]) == _stored_as_utc(estimated)


def test_assigned_at_is_serialized_like_the_other_dates(client, auth_headers, db_session):
    # Seccion 7: ShipmentListOut serializa las fechas igual que ShipmentOut, sin formato propio.
    # Con el mismo instante en ambos campos el texto debe coincidir (el sufijo `Z` lo exige
    # test_utc_serialization.py).
    instant = datetime(2026, 3, 15, 13, 45, 30)
    shipment = _seed(
        db_session, OrderStatus.delivered, assigned_at=instant, estimated_delivery=instant, actual_delivery=instant,
    )

    item = _get_list(client, auth_headers)[0]
    detail = client.get(f"/api/shipments/{shipment.id}", headers=auth_headers).json()

    assert item["assigned_at"] == item["estimated_delivery"] == item["actual_delivery"]
    assert item["estimated_delivery"] == detail["estimated_delivery"]
    assert item["actual_delivery"] == detail["actual_delivery"]


def test_real_assignment_is_reflected_in_the_list(client, auth_headers, db_session, publish_mocks):
    vehicle, driver = _make_resources(db_session, available=True)
    shipment = _seed(db_session, OrderStatus.pending, priority=OrderPriority.high)

    # Antes de asignar: assigned_at presente y null
    before = _get_list(client, auth_headers, status="pending")
    assert [item["id"] for item in before] == [str(shipment.id)]
    assert "assigned_at" in before[0] and before[0]["assigned_at"] is None

    requested_from = datetime.now(timezone.utc)
    assign = client.post(f"/api/shipments/{shipment.id}/assign", headers=auth_headers)
    requested_to = datetime.now(timezone.utc)
    assert assign.status_code == 200
    assert assign.json()["assignment_created"] is True

    db_session.refresh(shipment)
    assert shipment.assigned_at is not None  # lo fija la asignacion real (Shipment.assigned_at)

    # Despues: el listado lo expone sin reinterpretarlo
    assigned = _get_list(client, auth_headers, status="assigned")
    assert [item["id"] for item in assigned] == [str(shipment.id)]
    item = assigned[0]
    assert set(item) == SHIPMENT_LIST_OUT_KEYS
    assert item["status"] == "assigned"
    assert item["vehicle_id"] == str(vehicle.id) and item["driver_id"] == str(driver.id)
    assert item["priority"] == "high"  # la asignacion no altera Order.priority
    # Mismo valor que el almacenado, leido como UTC, sin desplazamiento (solo lectura SQLite; la
    # convencion UTC de escritura contra PostgreSQL queda fuera de este bloque)
    assert _as_utc(item["assigned_at"]) == _stored_as_utc(shipment.assigned_at)
    assert requested_from - timedelta(seconds=2) <= _as_utc(item["assigned_at"]) <= requested_to + timedelta(seconds=2)
    # estimated_delivery se conserva tal como la fija la asignacion (D6: assigned_at + 4 h)
    assert _as_utc(item["estimated_delivery"]) == _stored_as_utc(shipment.estimated_delivery)
    assert _as_utc(item["estimated_delivery"]) - _as_utc(item["assigned_at"]) == timedelta(hours=4)

    # El envio ya no aparece como pendiente
    assert _get_list(client, auth_headers, status="pending") == []


# ------------------------------------------------------------------ 4. prioridad

def test_priority_comes_from_the_related_order_for_every_value(client, auth_headers, db_session):
    expected = {}
    for priority in (OrderPriority.critical, OrderPriority.normal, OrderPriority.high):
        shipment = _seed(db_session, OrderStatus.pending, priority=priority)
        expected[str(shipment.id)] = priority.value

    body = _get_list(client, auth_headers)

    assert {item["id"]: item["priority"] for item in body} == expected
    assert set(expected.values()) == {"normal", "high", "critical"}
    for item in body:
        assert item["priority"] in {"normal", "high", "critical"}


def test_priority_is_not_a_shipments_column():
    # Seccion 7: no existe ni se anade `priority` en shipments
    assert "priority" not in Shipment.__table__.columns
    assert not hasattr(Shipment, "priority")


# ------------------------------------------ 5. campos exigidos por WF1 y WF2 (status)

def test_in_transit_items_carry_the_fields_wf2_requires(client, auth_headers, db_session):
    resources = _make_resources(db_session)
    shipments = [
        _seed(
            db_session, OrderStatus.in_transit, priority=priority, assigned_at=BASE + timedelta(minutes=n),
            estimated_delivery=BASE + timedelta(minutes=n, hours=4), resources=resources if n == 0 else None,
        )
        for n, priority in enumerate((OrderPriority.normal, OrderPriority.high, OrderPriority.critical))
    ]
    _seed(db_session, OrderStatus.pending)

    body = _get_list(client, auth_headers, status="in_transit")

    assert {item["id"] for item in body} == {str(s.id) for s in shipments}
    for item in body:
        for key in ("id", "assigned_at", "estimated_delivery", "priority"):
            assert key in item, key
            assert item[key] is not None, key
        uuid.UUID(item["id"])


def test_pending_items_carry_id_for_wf1_cron(client, auth_headers, db_session):
    shipment = _seed(db_session, OrderStatus.pending)
    _seed(db_session, OrderStatus.in_transit)

    body = _get_list(client, auth_headers, status="pending")

    assert [item["id"] for item in body] == [str(shipment.id)]


# --------------------------------------------------------------- 6. filtro y orden

def test_unfiltered_order_is_orders_created_at_then_shipment_id(client, auth_headers, db_session):
    # created_at explicito. Los ids de Shipment y de Order NO siguen el orden esperado y las
    # prioridades van en contra de la antiguedad: la prioridad no altera el orden (seccion 7).
    tie = BASE + timedelta(minutes=5)
    specs = [
        (3, OrderStatus.delivered, OrderPriority.normal, BASE + timedelta(minutes=9)),
        (7, OrderStatus.pending, OrderPriority.critical, tie),
        (2, OrderStatus.in_transit, OrderPriority.normal, tie),
        (5, OrderStatus.assigned, OrderPriority.high, BASE + timedelta(minutes=1)),
        (1, OrderStatus.pending, OrderPriority.critical, BASE + timedelta(minutes=12)),
    ]
    for n, status_value, priority, created_at in specs:
        _seed(db_session, status_value, priority=priority, created_at=created_at, shipment_id=uuid.UUID(int=n))

    body = _get_list(client, auth_headers)

    # 1) created_at ASC; 2) a igualdad (n=7 y n=2), shipments.id ASC
    assert [item["id"] for item in body] == [str(uuid.UUID(int=n)) for n in (5, 2, 7, 3, 1)]


def test_status_filter_keeps_order_and_returns_the_new_fields(client, auth_headers, db_session):
    tie = BASE + timedelta(minutes=5)
    rows = [
        (9, OrderStatus.pending, OrderPriority.high, tie),
        (4, OrderStatus.pending, OrderPriority.normal, tie),
        (6, OrderStatus.pending, OrderPriority.critical, BASE + timedelta(minutes=2)),
        (8, OrderStatus.in_transit, OrderPriority.normal, BASE),
    ]
    for n, status_value, priority, created_at in rows:
        _seed(db_session, status_value, priority=priority, created_at=created_at, shipment_id=uuid.UUID(int=n))

    pending = _get_list(client, auth_headers, status="pending")
    in_transit = _get_list(client, auth_headers, status="in_transit")

    assert [item["id"] for item in pending] == [str(uuid.UUID(int=n)) for n in (6, 4, 9)]
    assert [item["priority"] for item in pending] == ["critical", "normal", "high"]
    assert [item["id"] for item in in_transit] == [str(uuid.UUID(int=8))]
    for item in pending + in_transit:
        assert set(item) == SHIPMENT_LIST_OUT_KEYS


@pytest.mark.parametrize("status_value", [s.value for s in OrderStatus])
def test_status_filter_accepts_every_status_with_the_new_shape(client, auth_headers, db_session, status_value):
    by_status = {s: _seed(db_session, s) for s in OrderStatus}

    body = _get_list(client, auth_headers, status=status_value)

    assert [item["id"] for item in body] == [str(by_status[OrderStatus(status_value)].id)]
    assert set(body[0]) == SHIPMENT_LIST_OUT_KEYS


def test_status_filter_without_matches_and_invalid_value_keep_their_behaviour(client, auth_headers, db_session):
    _seed(db_session, OrderStatus.pending)

    assert _get_list(client, auth_headers, status="delivered") == []
    invalid = client.get("/api/shipments?status=IN_TRANSIT", headers=auth_headers)
    assert invalid.status_code == 422
    assert invalid.json()["detail"][0]["loc"] == ["query", "status"]


def test_list_reads_priority_in_the_same_query_without_n_plus_one(client, auth_headers, db_session):
    # Se consulta Shipment junto con Order.priority: el numero de SELECT sobre shipments/orders no
    # depende de cuantos envios haya (un acceso perezoso a Shipment.order anadiria uno por fila).
    for priority in (OrderPriority.normal, OrderPriority.high, OrderPriority.critical, OrderPriority.normal):
        _seed(db_session, OrderStatus.pending, priority=priority)

    statements = []
    bind = db_session.get_bind()

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(bind, "before_cursor_execute", capture)
    try:
        body = _get_list(client, auth_headers)
    finally:
        event.remove(bind, "before_cursor_execute", capture)

    assert len(body) == 4
    shipment_queries = [s for s in statements if "FROM shipments" in s]
    touching_orders = [s for s in statements if re.search(r"\borders\b", s)]
    assert len(shipment_queries) == 1
    assert "JOIN orders" in shipment_queries[0]
    assert touching_orders == shipment_queries  # ninguna consulta adicional a orders (ni perezosa)


# ------------------------------------------- 7. regresion: las demas rutas siguen en ShipmentOut

def test_get_shipment_by_id_keeps_shipment_out(client, auth_headers, db_session):
    shipment = _seed(db_session, OrderStatus.in_transit, priority=OrderPriority.critical, assigned_at=BASE)

    detail = client.get(f"/api/shipments/{shipment.id}", headers=auth_headers).json()

    assert set(detail) == SHIPMENT_OUT_KEYS
    assert "priority" not in detail and "assigned_at" not in detail


def test_patch_status_keeps_shipment_out(client, auth_headers, db_session, publish_mocks):
    shipment = _seed(db_session, OrderStatus.assigned, priority=OrderPriority.high, assigned_at=BASE)

    response = client.patch(
        f"/api/shipments/{shipment.id}/status", json={"status": "in_transit"}, headers=auth_headers,
    )

    assert response.status_code == 200
    assert set(response.json()) == SHIPMENT_OUT_KEYS
    assert "priority" not in response.json() and "assigned_at" not in response.json()


def test_patch_risk_keeps_shipment_out(client, n8n_headers, db_session, publish_mocks):
    shipment = _seed(db_session, OrderStatus.in_transit, priority=OrderPriority.critical, assigned_at=BASE)

    response = client.patch(
        f"/api/shipments/{shipment.id}/risk", json={"delay_risk_score": 0.5}, headers=n8n_headers,
    )

    assert response.status_code == 200
    assert set(response.json()) == SHIPMENT_OUT_KEYS
    assert "priority" not in response.json() and "assigned_at" not in response.json()
    assert response.json()["delay_risk_score"] == 0.5
