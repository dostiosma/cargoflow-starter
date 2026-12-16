"""Serializacion UTC explicita de las respuestas JSON (master spec, secciones 6, 7 y 14).

Contrato: todas las propiedades `datetime` de los esquemas de respuesta se serializan en JSON como
un instante UTC con sufijo `Z`:

* un `datetime` sin zona se interpreta como UTC;
* un `datetime` con zona se convierte al instante UTC equivalente ANTES de generar el texto;
* los microsegundos se conservan (el texto que genera Pydantic lleva seis digitos cuando hay
  fraccion; con microsegundo 0 el serializador estandar no escribe fraccion);
* `None` sigue siendo `null`;
* solo cambia la serializacion JSON: `model_dump()` en modo Python entrega el `datetime` original,
  el JSON Schema conserva `type: string` y `format: date-time`, y la obligatoriedad, la nulabilidad
  y los valores por defecto de cada campo no cambian.

Alcance: pruebas unitarias del tipo `UtcTimestamp` y de los cinco esquemas, mas pruebas HTTP con
FastAPI sobre SQLite. El recorrido PostgreSQL -> ORM -> FastAPI -> HTTP (seccion 14) esta en
tests/pg_concurrency/test_t3l_utc_serialization.py: SQLite complementa, no sustituye, esa prueba.
La persistencia UTC de las columnas (UtcDateTime) tiene sus propias pruebas
(test_db_types.py, test_utc_datetime_columns.py) y no cambia aqui.
"""
import json
import re
import typing
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, TypeAdapter
from pydantic_core import PydanticUndefined

import app.routers.orders as orders_module
import app.routers.shipments as shipments_module
import app.schemas as schemas_module
import app.shipment_lifecycle as lifecycle_module
from app import operating_day
from app.config import settings
from app.main import app as fastapi_app
from app.models import (
    Driver, DriverStatus, Order, OrderPriority, OrderStatus, Shipment, User, UserRole, Vehicle,
    VehicleStatus, VehicleType,
)
from app.schemas import (
    DriverRouteOrderOut, DriverRouteShipmentOut, OrderOut, ShipmentListOut, ShipmentOut, UserOut,
)
from app.utc_serialization import UtcTimestamp

UTC = timezone.utc
MINUS_5 = timezone(timedelta(hours=-5), "COT")
PLUS_5_30 = timezone(timedelta(hours=5, minutes=30), "IST")

# Texto de fecha del contrato: instante UTC, fraccion opcional de seis digitos y sufijo Z.
UTC_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{6})?Z$")

ID_1 = uuid.UUID(int=1)
ID_2 = uuid.UUID(int=2)

# Instante de referencia con microsegundos (naive = como lo entrega una columna `timestamp`).
STORED = datetime(2026, 3, 15, 13, 45, 30, 123456)
STORED_TEXT = "2026-03-15T13:45:30.123456Z"
ETA = STORED + timedelta(hours=4)
ETA_TEXT = "2026-03-15T17:45:30.123456Z"
DELIVERED = datetime(2026, 3, 15, 16, 20, 5, 654321)
DELIVERED_TEXT = "2026-03-15T16:20:05.654321Z"


def parse_utc_text(text):
    """Texto de fecha de la API -> instante UTC con zona (exige el contrato: termina en Z)."""
    assert UTC_TEXT.match(text), f"no cumple el contrato UTC con sufijo Z: {text!r}"
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# --------------------------------------------------------------------------------------------
# Los cinco esquemas: constructores, fechas, obligatoriedad y nulabilidad (contrato literal)
# --------------------------------------------------------------------------------------------
def build_user_out(dates):
    return UserOut(id=ID_1, email="usuario@example.com", role="admin", **dates)


def build_order_out(dates):
    return OrderOut(
        id=ID_1, customer_name="Cliente", origin_address="A", destination_address="B",
        priority=OrderPriority.normal, status=OrderStatus.pending, **dates,
    )


def build_shipment_out(dates):
    return ShipmentOut(id=ID_1, order_id=ID_2, status=OrderStatus.assigned, **dates)


def build_shipment_list_out(dates):
    return ShipmentListOut(
        id=ID_1, order_id=ID_2, status=OrderStatus.assigned, priority=OrderPriority.high, **dates,
    )


def build_driver_route_out(dates):
    order = DriverRouteOrderOut(
        customer_name="Cliente", origin_address="A", destination_address="B", priority=OrderPriority.normal,
    )
    return DriverRouteShipmentOut(id=ID_1, status=OrderStatus.in_transit, order=order, **dates)


# nombre -> (clase, constructor, campos de fecha, campos requeridos, campos que admiten null)
SCHEMAS = {
    "UserOut": (UserOut, build_user_out, ("created_at",), {"created_at"}, set()),
    "OrderOut": (OrderOut, build_order_out, ("created_at",), {"created_at"}, set()),
    "ShipmentOut": (
        ShipmentOut, build_shipment_out, ("estimated_delivery", "actual_delivery"),
        set(), {"estimated_delivery", "actual_delivery"},
    ),
    "ShipmentListOut": (
        ShipmentListOut, build_shipment_list_out, ("assigned_at", "estimated_delivery", "actual_delivery"),
        {"assigned_at"}, {"assigned_at", "estimated_delivery", "actual_delivery"},
    ),
    "DriverRouteShipmentOut": (
        DriverRouteShipmentOut, build_driver_route_out, ("assigned_at", "estimated_delivery", "actual_delivery"),
        {"assigned_at", "estimated_delivery", "actual_delivery"}, {"actual_delivery"},
    ),
}
SCHEMA_IDS = list(SCHEMAS)
schema_param = pytest.mark.parametrize("name", SCHEMA_IDS)
NULLABLE_SCHEMA_IDS = [name for name, spec in SCHEMAS.items() if spec[4]]
ROUTED_SCHEMA_IDS = [name for name in SCHEMAS if name != "UserOut"]   # UserOut no lo devuelve ninguna ruta aun


def all_dates(name, value):
    """Los campos de fecha del esquema `name`, todos con el mismo valor."""
    return {field: value for field in SCHEMAS[name][2]}


def dumped(model):
    """JSON real (cadena) del modelo, vuelto a cargar para inspeccionar cada propiedad."""
    return json.loads(model.model_dump_json())


# --------------------------------------------------------------------------------------------
# UtcTimestamp y la regla naive / aware
# --------------------------------------------------------------------------------------------
class Probe(BaseModel):
    required: UtcTimestamp
    nullable: UtcTimestamp | None = None


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param(datetime(2026, 1, 15, 15, 0, 0, 123456), "2026-01-15T15:00:00.123456Z", id="naive-is-utc"),
        pytest.param(
            datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=UTC), "2026-01-15T15:00:00.123456Z", id="aware-utc",
        ),
        pytest.param(
            datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5), "2026-01-15T15:00:00.123456Z", id="aware-minus-5",
        ),
        pytest.param(
            datetime(2026, 1, 15, 20, 30, 0, 123456, tzinfo=PLUS_5_30), "2026-01-15T15:00:00.123456Z",
            id="aware-plus-5-30",
        ),
        pytest.param(
            datetime(2026, 1, 15, 23, 30, 0, 123456, tzinfo=MINUS_5), "2026-01-16T04:30:00.123456Z",
            id="aware-crosses-the-utc-date",
        ),
        pytest.param(
            datetime(2026, 1, 1, 2, 0, 0, 1, tzinfo=PLUS_5_30), "2025-12-31T20:30:00.000001Z",
            id="aware-crosses-the-year",
        ),
    ],
)
def test_naive_is_taken_as_utc_and_aware_is_converted_before_formatting(value, expected):
    assert dumped(Probe(required=value))["required"] == expected


def test_two_representations_of_the_same_instant_give_the_same_text():
    texts = {
        dumped(Probe(required=value))["required"]
        for value in (
            datetime(2026, 1, 15, 15, 0, 0, 123456),                          # naive = UTC
            datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=UTC),
            datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5),
            datetime(2026, 1, 15, 20, 30, 0, 123456, tzinfo=PLUS_5_30),
        )
    }
    assert texts == {"2026-01-15T15:00:00.123456Z"}


@pytest.mark.parametrize("microsecond", [1, 10, 120000, 654321, 999999])
@pytest.mark.parametrize("zone", [None, UTC, MINUS_5], ids=["naive", "utc", "minus-5"])
def test_all_six_digits_of_the_microseconds_are_kept(microsecond, zone):
    value = datetime(2026, 1, 15, 15, 0, 0, microsecond, tzinfo=zone)
    text = dumped(Probe(required=value))["required"]
    expected_fraction = f"{microsecond:06d}"          # los ceros a la derecha NO se recortan
    assert text.endswith(f".{expected_fraction}Z")
    assert UTC_TEXT.match(text)
    instant = value if value.tzinfo else value.replace(tzinfo=UTC)
    assert parse_utc_text(text) == instant
    assert parse_utc_text(text).microsecond == microsecond


def test_microsecond_zero_has_no_fraction_like_the_standard_serializer():
    # Comportamiento del serializador estandar de Pydantic al que delega UtcTimestamp (no se fuerza
    # ningun formato propio): sin microsegundos, sin fraccion. Sigue siendo un instante UTC con Z.
    assert dumped(Probe(required=datetime(2026, 1, 15, 15, 0, 0)))["required"] == "2026-01-15T15:00:00Z"


def test_null_stays_null_and_the_default_stays_null():
    assert dumped(Probe(required=STORED))["nullable"] is None
    assert dumped(Probe(required=STORED, nullable=None))["nullable"] is None
    assert dumped(Probe(required=STORED, nullable=ETA))["nullable"] == ETA_TEXT


def test_python_mode_keeps_the_original_datetime_objects():
    aware = datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5)
    naive = datetime(2026, 1, 15, 15, 0, 0, 123456)
    model = Probe(required=aware, nullable=naive)
    for result in (model.model_dump(), model.model_dump(mode="python")):
        assert result["required"] == aware and result["required"].utcoffset() == timedelta(hours=-5)
        assert result["nullable"] == naive and result["nullable"].tzinfo is None
        assert isinstance(result["required"], datetime) and isinstance(result["nullable"], datetime)
    # serializar a JSON no muta el objeto ni el modelo
    model.model_dump_json()
    assert model.required == aware and model.required.utcoffset() == timedelta(hours=-5)
    assert model.nullable == naive and model.nullable.tzinfo is None
    # el modo JSON si produce el texto UTC
    assert model.model_dump(mode="json") == {
        "required": "2026-01-15T15:00:00.123456Z", "nullable": "2026-01-15T15:00:00.123456Z",
    }


def test_validation_still_accepts_what_a_plain_datetime_accepted():
    # la validacion no cambia: texto con o sin zona, y objetos datetime
    assert Probe(required="2026-01-15T15:00:00Z").required == datetime(2026, 1, 15, 15, 0, tzinfo=UTC)
    assert Probe(required="2026-01-15T10:00:00-05:00").required.utcoffset() == timedelta(hours=-5)
    assert Probe(required="2026-01-15T15:00:00").required.tzinfo is None
    with pytest.raises(Exception):
        Probe(required="no es una fecha")


# --------------------------------------------------------------------------------------------
# Los cinco esquemas
# --------------------------------------------------------------------------------------------
@schema_param
def test_every_date_field_of_the_schema_is_serialized_as_utc(name):
    _, build, _, _, _ = SCHEMAS[name]
    for value in (
        STORED,                                                                  # naive
        STORED.replace(tzinfo=UTC),                                              # aware UTC
        STORED.replace(tzinfo=UTC).astimezone(MINUS_5),                          # aware -05:00, mismo instante
    ):
        body = dumped(build(all_dates(name, value)))
        for field in SCHEMAS[name][2]:
            assert body[field] == STORED_TEXT, (name, field, value)


@schema_param
def test_model_dump_json_and_json_mode_dump_agree(name):
    _, build, _, _, _ = SCHEMAS[name]
    model = build(all_dates(name, STORED.replace(tzinfo=UTC).astimezone(MINUS_5)))
    assert model.model_dump(mode="json") == dumped(model)


@schema_param
def test_python_mode_of_the_schema_keeps_the_original_objects(name):
    _, build, fields, _, _ = SCHEMAS[name]
    aware = STORED.replace(tzinfo=UTC).astimezone(MINUS_5)
    model = build(all_dates(name, aware))
    result = model.model_dump()
    for field in fields:
        assert result[field] == aware and result[field].utcoffset() == timedelta(hours=-5), (name, field)
        assert getattr(model, field).utcoffset() == timedelta(hours=-5)
    naive_model = build(all_dates(name, STORED))
    for field in fields:
        assert naive_model.model_dump()[field] == STORED and naive_model.model_dump()[field].tzinfo is None


@pytest.mark.parametrize("name", NULLABLE_SCHEMA_IDS)
def test_nullable_fields_stay_null_in_json(name):
    _, build, fields, required, nullable = SCHEMAS[name]
    dates = all_dates(name, STORED)
    for field in nullable:
        dates[field] = None
    body = dumped(build(dates))
    for field in fields:
        assert body[field] is None if field in nullable else body[field] == STORED_TEXT


@schema_param
def test_required_nullable_and_default_of_every_date_field_are_unchanged(name):
    cls, build, fields, required, nullable = SCHEMAS[name]
    for field in fields:
        info = cls.model_fields[field]
        assert info.is_required() is (field in required), (name, field)
        # los opcionales de ShipmentOut / ShipmentListOut conservan su default `None`
        if field not in required:
            assert info.default is None, (name, field)
        else:
            assert info.default is PydanticUndefined, (name, field)
        # admite null exactamente donde lo admitia el campo `datetime | None`
        dates = all_dates(name, STORED)
        dates[field] = None
        if field in nullable:
            assert dumped(build(dates))[field] is None
        else:
            with pytest.raises(Exception):
                build(dates)
        # los requeridos fallan si faltan; los opcionales no
        missing = all_dates(name, STORED)
        del missing[field]
        if field in required:
            with pytest.raises(Exception):
                build(missing)
        else:
            assert dumped(build(missing))[field] is None


def test_the_listed_schemas_are_exactly_those_with_datetime_fields_and_all_use_utc_timestamp():
    """Ningun `datetime` sin UtcTimestamp en un esquema, y ningun esquema fuera de la lista con fechas."""
    metadata = UtcTimestamp.__metadata__[0]

    def flatten(annotation):
        """(contiene datetime, metadatos Annotated) de una anotacion, recorriendo uniones y Annotated."""
        found_datetime, found_metadata = False, []
        stack = [annotation]
        while stack:
            current = stack.pop()
            if current is datetime:
                found_datetime = True
            if typing.get_origin(current) is typing.Annotated:
                base, *extra = typing.get_args(current)
                found_metadata.extend(extra)
                stack.append(base)
            else:
                stack.extend(typing.get_args(current))
        return found_datetime, found_metadata

    found = {}
    for attr, cls in vars(schemas_module).items():
        if isinstance(cls, type) and issubclass(cls, BaseModel) and cls.__module__ == schemas_module.__name__:
            for field, info in cls.model_fields.items():
                has_datetime, extra = flatten(info.annotation)
                if has_datetime:
                    found.setdefault(attr, {})[field] = any(item is metadata for item in extra + list(info.metadata))
    expected = {name: {field: True for field in spec[2]} for name, spec in SCHEMAS.items()}
    assert found == expected


def test_user_out_is_not_used_by_any_route_yet():
    """UserOut se cubre a nivel de esquema mientras ninguna ruta lo use (spec, seccion 14).

    Si una ruta pasa a devolverlo, esta prueba falla a proposito: hay que anadir su prueba HTTP
    (el sufijo Z en la respuesta real) y retirar esta guarda.
    """
    users = [
        route.path for route in fastapi_app.routes
        if getattr(route, "response_model", None) is not None
        and UserOut in typing.get_args(route.response_model) + (route.response_model,)
    ]
    assert users == []


# --------------------------------------------------------------------------------------------
# JSON Schema y OpenAPI
# --------------------------------------------------------------------------------------------
def date_time_branches(prop):
    """(ramas de texto, hay rama null) de una propiedad; las ramas de texto deben ser string/date-time."""
    branches = prop.get("anyOf", [prop])
    text = [branch for branch in branches if branch.get("type") != "null"]
    return text, any(branch.get("type") == "null" for branch in branches)


def assert_date_time_property(prop, nullable, where):
    text, has_null = date_time_branches(prop)
    assert len(text) == 1, where
    assert text[0].get("type") == "string" and text[0].get("format") == "date-time", where
    assert has_null is nullable, where


@schema_param
@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_json_schema_keeps_string_date_time(name, mode):
    cls, _, fields, required, nullable = SCHEMAS[name]
    schema = cls.model_json_schema(mode=mode)
    for field in fields:
        assert_date_time_property(schema["properties"][field], field in nullable, f"{name}.{field} ({mode})")
    # la obligatoriedad que anuncia el esquema tampoco cambia (en modo serializacion Pydantic
    # tambien marca como requeridos los campos con valor por defecto)
    if mode == "validation":
        assert set(fields) & set(schema.get("required", [])) == required


@pytest.mark.parametrize("name", ROUTED_SCHEMA_IDS)
def test_openapi_document_keeps_string_date_time(name):
    cls, _, fields, _, nullable = SCHEMAS[name]
    fastapi_app.openapi_schema = None   # sin cache: refleja los esquemas actuales
    components = fastapi_app.openapi()["components"]["schemas"]
    used = [key for key in components if key in (name, f"{name}-Output", f"{name}-Input")]
    assert used, f"{name} no figura en el documento OpenAPI"
    for key in used:
        for field in fields:
            assert_date_time_property(components[key]["properties"][field], field in nullable, f"{key}.{field}")


# --------------------------------------------------------------------------------------------
# Objetos ORM (from_attributes=True) y listas
# --------------------------------------------------------------------------------------------
def orm_order(created_at):
    return Order(
        id=ID_1, customer_name="Cliente", origin_address="A", destination_address="B",
        priority=OrderPriority.normal, status=OrderStatus.pending, created_at=created_at,
    )


@pytest.mark.parametrize(
    "value",
    [STORED, STORED.replace(tzinfo=UTC), STORED.replace(tzinfo=UTC).astimezone(MINUS_5)],
    ids=["naive", "aware-utc", "aware-minus-5"],
)
def test_orm_objects_are_serialized_through_from_attributes(value):
    user = User(id=ID_1, email="usuario@example.com", role=UserRole.admin, created_at=value)
    assert UserOut.model_validate(user).model_dump(mode="json")["created_at"] == STORED_TEXT

    assert OrderOut.model_validate(orm_order(value)).model_dump(mode="json")["created_at"] == STORED_TEXT

    shipment = Shipment(
        id=ID_1, order_id=ID_2, status=OrderStatus.delivered,
        estimated_delivery=value, actual_delivery=value + timedelta(hours=1),
    )
    body = ShipmentOut.model_validate(shipment).model_dump(mode="json")
    assert body["estimated_delivery"] == STORED_TEXT
    assert body["actual_delivery"] == "2026-03-15T14:45:30.123456Z"

    route_shipment = Shipment(
        id=ID_1, order_id=ID_2, status=OrderStatus.in_transit, assigned_at=value,
        estimated_delivery=value + timedelta(hours=4), actual_delivery=None,
        order=orm_order(value),
    )
    route = DriverRouteShipmentOut.model_validate(route_shipment).model_dump(mode="json")
    assert route["assigned_at"] == STORED_TEXT
    assert route["estimated_delivery"] == ETA_TEXT
    assert route["actual_delivery"] is None
    # el objeto ORM no se toca al serializar
    assert route_shipment.assigned_at == value


def test_orm_objects_read_back_from_the_database_are_serialized_as_utc(db_session):
    order = orm_order(STORED.replace(tzinfo=UTC).astimezone(MINUS_5))
    order.id = uuid.uuid4()
    db_session.add(order)
    db_session.commit()
    shipment = Shipment(
        order_id=order.id, status=OrderStatus.delivered, assigned_at=STORED.replace(tzinfo=UTC).astimezone(MINUS_5),
        estimated_delivery=ETA, actual_delivery=DELIVERED,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(order)
    db_session.refresh(shipment)
    assert order.created_at.tzinfo is None            # la base devuelve UTC sin zona
    assert OrderOut.model_validate(order).model_dump(mode="json")["created_at"] == STORED_TEXT
    body = ShipmentOut.model_validate(shipment).model_dump(mode="json")
    assert body["estimated_delivery"] == ETA_TEXT and body["actual_delivery"] == DELIVERED_TEXT


def test_lists_of_models_serialize_every_item():
    orders = [
        OrderOut.model_validate(orm_order(value))
        for value in (STORED, STORED.replace(tzinfo=UTC), STORED.replace(tzinfo=UTC).astimezone(MINUS_5))
    ]
    adapter = TypeAdapter(list[OrderOut])
    assert [item["created_at"] for item in adapter.dump_python(orders, mode="json")] == [STORED_TEXT] * 3
    assert [item["created_at"] for item in json.loads(adapter.dump_json(orders))] == [STORED_TEXT] * 3
    # el modo Python entrega los objetos datetime originales, no texto
    python_mode = [item["created_at"] for item in adapter.dump_python(orders)]
    assert python_mode == [order.created_at for order in orders]
    assert all(isinstance(value, datetime) for value in python_mode)

    items = [
        build_shipment_list_out({"assigned_at": None, "estimated_delivery": None, "actual_delivery": None}),
        build_shipment_list_out({"assigned_at": STORED, "estimated_delivery": ETA, "actual_delivery": None}),
        build_shipment_list_out({
            "assigned_at": STORED.replace(tzinfo=UTC).astimezone(MINUS_5), "estimated_delivery": ETA.replace(tzinfo=UTC),
            "actual_delivery": DELIVERED,
        }),
    ]
    rows = json.loads(TypeAdapter(list[ShipmentListOut]).dump_json(items))
    assert [row["assigned_at"] for row in rows] == [None, STORED_TEXT, STORED_TEXT]
    assert [row["estimated_delivery"] for row in rows] == [None, ETA_TEXT, ETA_TEXT]
    assert [row["actual_delivery"] for row in rows] == [None, None, DELIVERED_TEXT]


# --------------------------------------------------------------------------------------------
# HTTP (FastAPI sobre SQLite): el sufijo Z llega realmente en la respuesta
# --------------------------------------------------------------------------------------------
@pytest.fixture()
def publish_mocks(monkeypatch):
    """Los publishers no tocan Redis real."""
    monkeypatch.setattr(shipments_module, "publish_shipment_risk_alert", MagicMock())
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", MagicMock())
    monkeypatch.setattr(orders_module, "publish_shipment_status_changed", MagicMock())


@pytest.fixture()
def n8n_headers(monkeypatch):
    """PATCH /api/shipments/{id}/risk esta reservado a la identidad de servicio de n8n (spec, seccion 10)."""
    api_key = "test-n8n-service-key"
    monkeypatch.setattr(settings, "n8n_api_key", api_key)
    return {"X-N8N-API-Key": api_key}


def clock_returning(instant):
    """Sustituto de `datetime` cuyo now() devuelve siempre `instant` (aware)."""

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant

    return FixedDatetime


def make_resources(db_session, busy=True):
    user = User(email=f"conductor-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", role=UserRole.driver)
    db_session.add(user)
    db_session.commit()
    vehicle = Vehicle(
        plate=f"UTC-{uuid.uuid4().hex[:4].upper()}", type=VehicleType.van, capacity_kg=1000,
        status=VehicleStatus.in_use if busy else VehicleStatus.available,
    )
    driver = Driver(
        user_id=user.id, name="Conductor UTC", status=DriverStatus.busy if busy else DriverStatus.available,
    )
    db_session.add_all([vehicle, driver])
    db_session.commit()
    db_session.refresh(vehicle)
    db_session.refresh(driver)
    return vehicle, driver


def seed(db_session, status, *, resources=None, created_at=STORED, assigned_at=None, estimated_delivery=None,
         actual_delivery=None, priority=OrderPriority.normal):
    order = Order(
        customer_name="Cliente UTC", origin_address="Origen", destination_address="Destino",
        priority=priority, status=status, created_at=created_at,
    )
    db_session.add(order)
    db_session.commit()
    vehicle, driver = resources if resources else (None, None)
    shipment = Shipment(
        order_id=order.id, vehicle_id=vehicle.id if vehicle else None, driver_id=driver.id if driver else None,
        status=status, assigned_at=assigned_at, estimated_delivery=estimated_delivery,
        actual_delivery=actual_delivery,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(order)
    db_session.refresh(shipment)
    return order, shipment


def get_ok(client, headers, url, **kwargs):
    response = client.get(url, headers=headers, **kwargs)
    assert response.status_code == 200, response.text
    return response


# ---- OrderOut: POST /api/orders, GET /api/orders, GET /api/orders/{id}, PATCH /api/orders/{id}/status
def test_order_endpoints_return_the_known_created_at_as_utc_with_z(client, auth_headers, db_session, publish_mocks):
    order, _ = seed(db_session, OrderStatus.pending, created_at=STORED)

    listing = get_ok(client, auth_headers, "/api/orders")
    item = next(row for row in listing.json() if row["id"] == str(order.id))
    detail = get_ok(client, auth_headers, f"/api/orders/{order.id}")
    cancelled = client.patch(f"/api/orders/{order.id}/status", json={"status": "cancelled"}, headers=auth_headers)

    assert cancelled.status_code == 200, cancelled.text
    assert item["created_at"] == detail.json()["created_at"] == cancelled.json()["created_at"] == STORED_TEXT
    # lo que viaja por el cable: el texto con Z, no una conversion posterior del cliente de pruebas
    assert f'"created_at":"{STORED_TEXT}"' in detail.text.replace(" ", "")


def test_post_order_returns_created_at_with_z_and_it_matches_the_stored_instant(client, auth_headers, db_session,
                                                                                 publish_mocks):
    response = client.post(
        "/api/orders",
        json={"customer_name": "Cliente POST", "origin_address": "A", "destination_address": "B"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    created = parse_utc_text(body["created_at"])

    stored = db_session.get(Order, uuid.UUID(body["id"]))
    db_session.refresh(stored)
    assert stored.created_at.tzinfo is None
    assert created == stored.created_at.replace(tzinfo=UTC)

    # las lecturas posteriores devuelven exactamente el mismo texto
    assert get_ok(client, auth_headers, f"/api/orders/{body['id']}").json()["created_at"] == body["created_at"]
    listed = next(row for row in get_ok(client, auth_headers, "/api/orders").json() if row["id"] == body["id"])
    assert listed["created_at"] == body["created_at"]


# ---- ShipmentOut: GET /api/shipments/{id}, PATCH /status, PATCH /risk
def test_shipment_detail_status_and_risk_return_dates_as_utc_with_z(client, auth_headers, n8n_headers, db_session,
                                                                    publish_mocks, monkeypatch):
    _, shipment = seed(
        db_session, OrderStatus.assigned, resources=make_resources(db_session),
        assigned_at=STORED, estimated_delivery=ETA,
    )
    url = f"/api/shipments/{shipment.id}"

    detail = get_ok(client, auth_headers, url)
    assert detail.json()["estimated_delivery"] == ETA_TEXT and detail.json()["actual_delivery"] is None
    assert f'"estimated_delivery":"{ETA_TEXT}"' in detail.text.replace(" ", "")

    in_transit = client.patch(f"{url}/status", json={"status": "in_transit"}, headers=auth_headers)
    assert in_transit.status_code == 200, in_transit.text
    assert in_transit.json()["estimated_delivery"] == ETA_TEXT and in_transit.json()["actual_delivery"] is None

    risk = client.patch(f"{url}/risk", json={"delay_risk_score": 0.5}, headers=n8n_headers)
    assert risk.status_code == 200, risk.text
    assert risk.json()["estimated_delivery"] == ETA_TEXT and risk.json()["actual_delivery"] is None
    assert risk.json()["delay_risk_score"] == 0.5

    # el instante de entrega lo fija la aplicacion (reloj con zona distinta de UTC): sale convertido a UTC
    monkeypatch.setattr(lifecycle_module, "datetime", clock_returning(DELIVERED.replace(tzinfo=UTC).astimezone(MINUS_5)))
    delivered = client.patch(f"{url}/status", json={"status": "delivered"}, headers=auth_headers)
    assert delivered.status_code == 200, delivered.text
    assert delivered.json()["estimated_delivery"] == ETA_TEXT
    assert delivered.json()["actual_delivery"] == DELIVERED_TEXT
    assert get_ok(client, auth_headers, url).json()["actual_delivery"] == DELIVERED_TEXT


# ---- ShipmentListOut: GET /api/shipments
def test_shipment_list_returns_every_date_as_utc_with_z_and_nulls_as_null(client, auth_headers, db_session):
    _, pending = seed(db_session, OrderStatus.pending, created_at=STORED)
    _, delivered = seed(
        db_session, OrderStatus.delivered, resources=make_resources(db_session), created_at=STORED + timedelta(seconds=1),
        assigned_at=STORED, estimated_delivery=ETA, actual_delivery=DELIVERED,
    )

    rows = {row["id"]: row for row in get_ok(client, auth_headers, "/api/shipments").json()}

    assert rows[str(pending.id)]["assigned_at"] is None
    assert rows[str(pending.id)]["estimated_delivery"] is None
    assert rows[str(pending.id)]["actual_delivery"] is None
    row = rows[str(delivered.id)]
    assert (row["assigned_at"], row["estimated_delivery"], row["actual_delivery"]) == (
        STORED_TEXT, ETA_TEXT, DELIVERED_TEXT,
    )
    # misma representacion que ShipmentOut para el mismo valor (sin formato propio en la lista)
    detail = get_ok(client, auth_headers, f"/api/shipments/{delivered.id}").json()
    assert row["estimated_delivery"] == detail["estimated_delivery"]
    assert row["actual_delivery"] == detail["actual_delivery"]
    # la lista completa (varios elementos) serializa cada uno
    assert len(rows) == 2


# ---- DriverRouteShipmentOut: GET /api/drivers/{id}/shipments
def test_driver_route_returns_every_date_as_utc_with_z(client, auth_headers, db_session, publish_mocks, monkeypatch):
    now = datetime(2026, 3, 15, 15, 0, tzinfo=UTC)                       # 10:00 en Bogota
    monkeypatch.setattr(operating_day, "utc_now", lambda: now)
    resources = make_resources(db_session)
    _, driver = resources
    active_assigned = datetime(2026, 3, 15, 13, 0, 0, 100000)
    _, in_transit = seed(
        db_session, OrderStatus.in_transit, resources=resources, created_at=STORED,
        assigned_at=active_assigned, estimated_delivery=active_assigned + timedelta(hours=4),
    )
    _, delivered = seed(
        db_session, OrderStatus.delivered, resources=resources, created_at=STORED + timedelta(seconds=1),
        assigned_at=datetime(2026, 3, 15, 12, 0, 0, 200000), estimated_delivery=datetime(2026, 3, 15, 16, 0, 0, 200000),
        actual_delivery=DELIVERED,
    )

    rows = {row["id"]: row for row in get_ok(client, auth_headers, f"/api/drivers/{driver.id}/shipments").json()}

    assert set(rows) == {str(in_transit.id), str(delivered.id)}
    active = rows[str(in_transit.id)]
    assert active["assigned_at"] == "2026-03-15T13:00:00.100000Z"
    assert active["estimated_delivery"] == "2026-03-15T17:00:00.100000Z"
    assert active["actual_delivery"] is None
    done = rows[str(delivered.id)]
    assert done["assigned_at"] == "2026-03-15T12:00:00.200000Z"
    assert done["estimated_delivery"] == "2026-03-15T16:00:00.200000Z"
    assert done["actual_delivery"] == DELIVERED_TEXT
