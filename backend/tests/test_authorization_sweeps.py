"""Bloque 2E-7: barridos transversales de autorizacion, derivados de la matriz del Master Spec (secciones 10.2, 10.4 y 14).

Dos barridos que cubren TODAS las rutas protegidas implementadas, no una por una. Lo que recorren sale de la
matriz de la seccion 10.2 del spec real y de las rutas registradas en FastAPI (tests/route_contract.py): una
operacion humana nueva que no tenga caso de barrido rompe `test_every_human_operation_has_a_sweep_case`.

1. API key en las rutas humanas (todas las protegidas cuya columna de servicio es «No»: solo admin, con propiedad de
   recurso y generales de usuario). La API key se IGNORA siempre (seccion 10.4):
   - sola, valida, invalida o vacia, con y sin N8N_API_KEY configurada: 401, sin ningun efecto y sin leer ninguna
     tabla (nunca 200, 403 ni 503);
   - un JWT valido sin API key: el resultado lo determinan sus permisos (los de la matriz);
   - el mismo JWT con API key valida, invalida o vacia: EXACTAMENTE el mismo resultado, nunca un 401 por ambiguedad.
2. Identidad de servicio. Con la API key valida y sin JWT solo se aceptan las cuatro operaciones del spec (GET
   /api/shipments con status=pending o status=in_transit, POST /api/shipments/{id}/assign y PATCH
   /api/shipments/{id}/risk), cada una con un EXITO real (fixtures que lo producen, para no confundir un error de
   negocio con uno de autorizacion). En el resto: 401 en las rutas humanas, 403 en GET /api/shipments sin status o con
   assigned, delivered o cancelled, y 405 en un metodo no registrado. Un recorrido de todas las rutas registradas
   por todos los metodos demuestra que no existe una quinta operacion aceptada.

Los contratos de precedencia de la seccion 10.4 en rutas dobles y de servicio (JWT y API key a la vez: 401; JWT valido
en la ruta de servicio: 403; sin N8N_API_KEY: 503) ya los fijan test_shipment_list_auth.py, test_assign_auth.py y
test_service_auth.py y no se repiten aqui. /health y /api/auth/login (publicas) y GET /api/reports/daily (no
implementada) no forman parte de ningun barrido.

Comparar «exactamente el mismo resultado» entre dos peticiones obliga a que cada una trabaje con su propio recurso
(una cancelacion o un cambio de estado no se repite sobre el mismo): los ids, las fechas y las placas de cada recurso
nuevo se normalizan y todo lo demas tiene que coincidir: el codigo, todas las cabeceras salvo las dinamicas (`date`,
`server` y `content-length`) y el cuerpo.
"""

import itertools
import re
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import BackgroundTasks
from route_contract import (
    METHODS,
    REPORTS_DAILY,
    SPEC_PATH,
    collect_registered_routes,
    fmt,
    parse_matrix,
    parse_section_7,
    parse_service_operations,
    service_kind,
    unimplemented_operations,
)
from sqlalchemy import event, inspect

from app import events as events_module
from app import n8n_client
from app.auth import create_access_token
from app.config import settings
from app.main import app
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
from app.routers import orders as orders_module
from app.routers import shipments as shipments_module

SERVICE_KEY = "clave-de-servicio-valida"
BASE = datetime(2026, 12, 7, 8, 0, 0)
KEYS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
KEY_IDS = ["valid_key", "wrong_key", "empty_key"]
IDENTITIES = ["admin", "driver_owner", "driver_without_record"]

# --------------------------------------------------------------- lo que se recorre, derivado del spec y del codigo

SPEC = SPEC_PATH.read_text(encoding="utf-8")
MATRIX = parse_matrix(SPEC)
UNIMPLEMENTED = unimplemented_operations(parse_section_7(SPEC))
PROTECTED = [row for row in MATRIX if row.operation not in UNIMPLEMENTED and row.public == "No"]
HUMAN = [row for row in PROTECTED if service_kind(row.service) == "no"]
SERVICE_OPERATIONS = parse_service_operations(SPEC)
REGISTERED = collect_registered_routes(app)
PROTECTED_OPERATIONS = {row.operation for row in PROTECTED}
HUMAN_OPERATIONS = {row.operation for row in HUMAN}

ORDER_BODY = {
    "customer_name": "Empresa XYZ",
    "origin_address": "Calle 1 # 2-3",
    "destination_address": "Carrera 4 # 5-6",
    "priority": "normal",
}
# Cuerpos validos de las operaciones que lo llevan (un cuerpo invalido podria ser un 422 antes de la autorizacion).
BODIES = {
    ("POST", "/api/orders"): ORDER_BODY,
    ("PATCH", "/api/orders/{id}/status"): {"status": "cancelled"},
    ("PATCH", "/api/shipments/{id}/status"): {"status": "in_transit"},
    ("PATCH", "/api/shipments/{id}/risk"): {"delay_risk_score": 0.9},
    ("PATCH", "/api/vehicles/{id}/status"): {"status": "maintenance"},
}

# Como se pide cada operacion humana, con un recurso NUEVO (el factory crea uno por peticion).
CASES = {
    ("GET", "/api/auth/me"): lambda f: ("/api/auth/me", None),
    ("GET", "/api/orders"): lambda f: ("/api/orders", None),
    ("POST", "/api/orders"): lambda f: ("/api/orders", ORDER_BODY),
    ("GET", "/api/orders/{id}"): lambda f: (f"/api/orders/{f.pending_order()}", None),
    ("PATCH", "/api/orders/{id}/status"): lambda f: (f"/api/orders/{f.pending_order()}/status", BODIES[("PATCH", "/api/orders/{id}/status")]),
    ("GET", "/api/shipments/{id}"): lambda f: (f"/api/shipments/{f.owned_shipment()}", None),
    ("PATCH", "/api/shipments/{id}/status"): lambda f: (f"/api/shipments/{f.owned_shipment()}/status", BODIES[("PATCH", "/api/shipments/{id}/status")]),
    ("GET", "/api/vehicles"): lambda f: ("/api/vehicles", None),
    ("PATCH", "/api/vehicles/{id}/status"): lambda f: (f"/api/vehicles/{f.available_vehicle()}/status", BODIES[("PATCH", "/api/vehicles/{id}/status")]),
    ("GET", "/api/drivers"): lambda f: ("/api/drivers", None),
    ("GET", "/api/drivers/{id}/shipments"): lambda f: (f"/api/drivers/{f.owner_driver_id}/shipments", None),
}


def _op_id(row):
    return fmt(row.operation)


def _allowed(row, identity):
    """Si la matriz da acceso a esa identidad humana (propiedad aparte: el factory crea recursos propios del driver)."""
    if identity == "admin":
        return row.admin == "Sí"
    if identity == "driver_owner":
        return row.driver in ("Sí", "Propios")
    return row.driver == "Sí"  # un driver sin Driver asociado no tiene recursos propios: solo lo «Sí» a todo driver


# ---------------------------------------------------------------------------------------- datos


def _make_user(db, email, role):
    user = User(email=email, password_hash="x", role=role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_driver(db, user, name, status):
    driver = Driver(user_id=user.id, name=name, status=status)
    db.add(driver)
    db.commit()
    db.refresh(driver)
    return driver


def _make_vehicle(db, plate, status):
    vehicle = Vehicle(plate=plate, type=VehicleType.van, capacity_kg=1000, status=status)
    db.add(vehicle)
    db.commit()
    db.refresh(vehicle)
    return vehicle


def _make_shipment(db, tag, status, driver=None, vehicle=None, created_at=None, assigned_at=None, risk=None):
    order = Order(
        customer_name=f"Cliente {tag}",
        origin_address=f"Origen {tag}",
        destination_address=f"Destino {tag}",
        priority=OrderPriority.normal,
        status=status,
        created_at=created_at,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    shipment = Shipment(
        order_id=order.id,
        vehicle_id=vehicle.id if vehicle else None,
        driver_id=driver.id if driver else None,
        assigned_at=assigned_at,
        estimated_delivery=assigned_at + timedelta(hours=4) if assigned_at else None,
        delay_risk_score=risk,
        status=status,
    )
    db.add(shipment)
    db.commit()
    db.refresh(shipment)
    return order, shipment


class Factory:
    """Crea recursos NUEVOS: una peticion que cancela o cambia de estado no se puede repetir sobre el mismo."""

    def __init__(self, db, owner_driver):
        self.db = db
        self.owner = owner_driver
        self.owner_driver_id = owner_driver.id
        self._counter = itertools.count(1)

    def _plate(self):
        return f"SWP-{next(self._counter):04d}"

    def pending_order(self):
        order, _ = _make_shipment(self.db, "nuevo", OrderStatus.pending)
        return str(order.id)

    def owned_shipment(self):
        vehicle = _make_vehicle(self.db, self._plate(), VehicleStatus.in_use)
        _, shipment = _make_shipment(
            self.db, "propio", OrderStatus.assigned, self.owner, vehicle, assigned_at=BASE
        )
        return str(shipment.id)

    def available_vehicle(self):
        return str(_make_vehicle(self.db, self._plate(), VehicleStatus.available).id)


def _bearer(user_id):
    token, _ = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def world(db_session):
    """Admin, un driver con Driver (y recursos propios), un driver sin Driver y los recursos de las cuatro operaciones.

    - La cola FIFO: p1 (el mas antiguo) y p2, ambos `pending`, con un vehiculo y un conductor libres: POST
      /api/shipments/{p1}/assign se completa de verdad (assignment_created true).
    - t: un envio `in_transit` de otro conductor: GET /api/shipments?status=in_transit lo lista y PATCH
      /api/shipments/{t}/risk se completa de verdad.
    Los ids se capturan aqui, antes de que exista el Probe: leer atributos de objetos expirados dentro de la
    prueba emitiria SELECT que contaminarian lo que el Probe registra.
    """
    admin = _make_user(db_session, "admin-2e7@example.com", UserRole.admin)
    owner_user = _make_user(db_session, "valeria-2e7@example.com", UserRole.driver)
    owner = _make_driver(db_session, owner_user, "Valeria Soto", DriverStatus.busy)
    nodriver = _make_user(db_session, "sin-driver-2e7@example.com", UserRole.driver)

    free_user = _make_user(db_session, "marta-2e7@example.com", UserRole.driver)
    _make_driver(db_session, free_user, "Marta Gil", DriverStatus.available)
    free_vehicle = _make_vehicle(db_session, "SWP-9001", VehicleStatus.available)

    other_user = _make_user(db_session, "zoraida-2e7@example.com", UserRole.driver)
    other = _make_driver(db_session, other_user, "Zoraida Mena", DriverStatus.busy)
    transit_vehicle = _make_vehicle(db_session, "SWP-9002", VehicleStatus.in_use)
    _, transit = _make_shipment(
        db_session, "transito", OrderStatus.in_transit, other, transit_vehicle, BASE, BASE + timedelta(minutes=5), 0.4
    )
    p1_order, p1 = _make_shipment(db_session, "cola1", OrderStatus.pending, created_at=BASE + timedelta(seconds=1))
    _, p2 = _make_shipment(db_session, "cola2", OrderStatus.pending, created_at=BASE + timedelta(seconds=2))

    return SimpleNamespace(
        jwt={
            "admin": _bearer(admin.id),
            "driver_owner": _bearer(owner_user.id),
            "driver_without_record": _bearer(nodriver.id),
        },
        factory=Factory(db_session, owner),
        owner_driver_id=owner.id,
        order_id=p1_order.id,
        p1_id=str(p1.id),
        p2_id=str(p2.id),
        transit_id=str(transit.id),
        free_vehicle_id=free_vehicle.id,
    )


# ---------------------------------------------------------------------------------- el Probe


def _snapshot(db):
    db.expire_all()
    snapshot = {}
    for model in (User, Vehicle, Driver, Order, Shipment):
        for row in db.query(model).all():
            snapshot[(model.__tablename__, row.id)] = {
                attr.key: getattr(row, attr.key) for attr in inspect(row).mapper.column_attrs
            }
    return snapshot


def _is_select(statement):
    return statement.lstrip().upper().startswith("SELECT")


class Probe:
    """Observa los efectos de una peticion: filas, commit, rollback, sentencias, eventos y tablas leidas."""

    def __init__(self, db, counters, statements, recording, effects):
        self._db = db
        self._counters = counters
        self._statements = statements
        self._recording = recording
        self.effects = effects
        self.rebase()

    def snapshot(self):
        self._recording[0] = False
        try:
            return _snapshot(self._db)
        finally:
            self._recording[0] = True

    def rebase(self):
        """Empieza a observar AHORA: lo que ocurrio antes (crear el recurso de la peticion) no cuenta."""
        self.before = self.snapshot()
        self._counters["commit"].clear()
        self._counters["rollback"].clear()
        self._statements.clear()
        self.effects.clear()

    @property
    def queried_tables(self):
        tables = set()
        for sql in self._statements:
            if _is_select(sql):
                tables.update(re.findall(r"(?:FROM|JOIN)\s+(\w+)", sql))
        return tables

    def assert_no_effects(self):
        """Ninguna fila cambia; ni commit, rollback ni escrituras; ni eventos, avisos ni punto FIFO."""
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.snapshot() == self.before
        assert len(self._counters["commit"]) == 0
        assert len(self._counters["rollback"]) == 0
        assert [sql for sql in self._statements if not _is_select(sql)] == []
        assert self.effects == []


@pytest.fixture(autouse=True)
def externals(monkeypatch):
    """Ninguna peticion sale a Redis ni a n8n; todo efecto externo (y el punto FIFO) queda registrado."""
    effects = []
    for module, names in (
        (orders_module, ["acquire_queue_point", "next_order_created_at", "apply_terminal_state"]),
        (orders_module, ["notify_order_created", "publish_shipment_status_changed"]),
        (shipments_module, ["acquire_queue_point", "apply_terminal_state"]),
        (shipments_module, ["publish_shipment_status_changed", "publish_shipment_risk_alert"]),
    ):
        for name in names:

            def wrapper(*args, _original=getattr(module, name), _label=f"{module.__name__}.{name}", **kwargs):
                effects.append(_label)
                return _original(*args, **kwargs)

            monkeypatch.setattr(module, name, wrapper)

    def fake_redis_from_url(*args, **kwargs):
        effects.append("redis.from_url")
        return MagicMock()

    def fake_httpx_post(*args, **kwargs):
        effects.append("httpx2.post")
        return MagicMock(status_code=200)

    real_add_task = BackgroundTasks.add_task

    def spy_add_task(self, func, *args, **kwargs):
        effects.append("BackgroundTasks.add_task")
        return real_add_task(self, func, *args, **kwargs)

    monkeypatch.setattr(events_module.redis, "from_url", fake_redis_from_url)
    monkeypatch.setattr(n8n_client.httpx2, "post", fake_httpx_post)
    monkeypatch.setattr(BackgroundTasks, "add_task", spy_add_task)
    monkeypatch.setattr(settings, "n8n_webhook_url", "http://n8n.invalid/webhook")
    monkeypatch.setattr(settings, "n8n_webhook_secret", "secreto-de-prueba")
    return effects


@pytest.fixture()
def probe(db_session, world, externals, monkeypatch):
    counters = {"commit": [], "rollback": []}
    real_commit, real_rollback = db_session.commit, db_session.rollback

    def counting_commit():
        counters["commit"].append(1)
        return real_commit()

    def counting_rollback():
        counters["rollback"].append(1)
        return real_rollback()

    monkeypatch.setattr(db_session, "commit", counting_commit)
    monkeypatch.setattr(db_session, "rollback", counting_rollback)

    statements, recording = [], [True]
    bind = db_session.get_bind()

    def record_statement(conn, cursor, statement, parameters, context, executemany):
        if recording[0]:
            statements.append(statement)

    event.listen(bind, "before_cursor_execute", record_statement)
    try:
        yield Probe(db_session, counters, statements, recording, externals)
    finally:
        event.remove(bind, "before_cursor_execute", record_statement)


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


# --------------------------------------------------------------------------------------- utilidades

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")
_PLATE = re.compile(r"SWP-\d+")


# Cabeceras que varian de una peticion a otra por motivos ajenos a la autorizacion: `date` y `server` las pone el servidor
# HTTP real, y `content-length` depende de la longitud del cuerpo, que cambia con los ids y las fechas de cada recurso
# nuevo aunque, una vez normalizado, el cuerpo sea el mismo. Todas las demas cabeceras tienen que coincidir.
DYNAMIC_HEADERS = frozenset({"date", "server", "content-length"})


def _normalize(text):
    """Sin los ids, fechas y placas de los recursos nuevos de cada peticion."""
    for pattern, token in ((_UUID, "<uuid>"), (_TIMESTAMP, "<ts>"), (_PLATE, "<plate>")):
        text = pattern.sub(token, text)
    return text


def _outcome(response):
    """Lo observable de una respuesta: codigo, TODAS las cabeceras salvo las dinamicas, y cuerpo, ya normalizados."""
    headers = sorted(
        (name.lower(), _normalize(value))
        for name, value in response.headers.multi_items()
        if name.lower() not in DYNAMIC_HEADERS
    )
    return response.status_code, headers, _normalize(response.text)


def _prepare(world, row):
    """Un recurso nuevo y la peticion que lo usa: (metodo, url, cuerpo)."""
    url, body = CASES[row.operation](world.factory)
    return row.method, url, body


def _send(client, request, headers):
    method, url, body = request
    return client.request(method, url, headers=headers, **({"json": body} if body is not None else {}))


# ---------------------------------------------------------------- 0. el helper de comparacion


class _FakeResponse:
    """Una respuesta con la unica interfaz que _outcome usa: status_code, headers.multi_items() y text."""

    def __init__(self, status_code=200, headers=None, text="{}"):
        self.status_code = status_code
        self.headers = SimpleNamespace(multi_items=lambda: list((headers or {}).items()))
        self.text = text


BODY = '{"id":"3f2b8c1e-5d4a-4e7b-9c1d-0a1b2c3d4e5f","plate":"SWP-0001","created_at":"2026-12-07T08:00:01.123456"}'


def test_outcome_ignores_the_ids_dates_and_plates_of_a_new_resource_and_the_dynamic_headers():
    first = _FakeResponse(200, {"Content-Type": "application/json", "Vary": "Origin", "Content-Length": "97", "Date": "a", "Server": "x"}, BODY)
    second_body = BODY.replace("3f2b8c1e-5d4a-4e7b-9c1d-0a1b2c3d4e5f", "11111111-2222-3333-4444-555555555555")
    second_body = second_body.replace("SWP-0001", "SWP-0042").replace("08:00:01.123456", "09:15:30")
    second = _FakeResponse(200, {"content-type": "application/json", "vary": "Origin", "content-length": "88", "date": "b"}, second_body)

    assert _outcome(first) == _outcome(second)


@pytest.mark.parametrize(
    "different",
    [
        pytest.param(_FakeResponse(403, {"content-type": "application/json", "vary": "Origin"}, BODY), id="status"),
        pytest.param(_FakeResponse(200, {"content-type": "application/json", "vary": "Origin"}, BODY.replace("created_at", "updated_at")), id="body"),
        pytest.param(_FakeResponse(200, {"content-type": "text/plain", "vary": "Origin"}, BODY), id="content_type"),
        pytest.param(_FakeResponse(200, {"content-type": "application/json", "vary": "Accept"}, BODY), id="header_value"),
        pytest.param(_FakeResponse(200, {"content-type": "application/json"}, BODY), id="header_missing"),
        pytest.param(
            _FakeResponse(200, {"content-type": "application/json", "vary": "Origin", "x-extra": "1"}, BODY), id="header_extra"
        ),
        pytest.param(
            _FakeResponse(200, {"content-type": "application/json", "vary": "Origin", "www-authenticate": "Bearer"}, BODY),
            id="www_authenticate",
        ),
    ],
)
def test_outcome_detects_a_difference_in_the_status_the_body_or_any_non_dynamic_header(different):
    reference = _FakeResponse(200, {"content-type": "application/json", "vary": "Origin"}, BODY)

    assert _outcome(different) != _outcome(reference)


# ---------------------------------------------------------------- 0. lo que se recorre


def test_every_human_operation_has_a_sweep_case():
    """Una operacion humana nueva en la matriz sin caso aqui (o un caso de una operacion que ya no existe) falla."""
    assert HUMAN_OPERATIONS == set(CASES), (
        f"sin caso: {sorted(map(fmt, HUMAN_OPERATIONS - set(CASES)))}; sobran: {sorted(map(fmt, set(CASES) - HUMAN_OPERATIONS))}"
    )


def test_the_sweeps_cover_the_protected_operations_and_nothing_else():
    registered = {route.operation for route in REGISTERED}
    # Rutas protegidas implementadas: humanas + las tres rutas dobles o de servicio (cuatro operaciones).
    assert PROTECTED_OPERATIONS <= registered
    assert len(HUMAN) == 11
    assert len(PROTECTED) - len(HUMAN) == 3
    # Ni las publicas ni la no implementada son operaciones protegidas.
    assert ("GET", "/health") not in PROTECTED_OPERATIONS
    assert ("POST", "/api/auth/login") not in PROTECTED_OPERATIONS
    assert REPORTS_DAILY not in PROTECTED_OPERATIONS and REPORTS_DAILY not in registered


def test_the_spec_names_exactly_the_four_service_operations():
    assert {(op.method, op.path, op.query) for op in SERVICE_OPERATIONS} == {
        ("GET", "/api/shipments", "status=pending"),
        ("GET", "/api/shipments", "status=in_transit"),
        ("POST", "/api/shipments/{id}/assign", None),
        ("PATCH", "/api/shipments/{id}/risk", None),
    }


# ---------------------------------------------------------------- 1. API key en rutas humanas


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("key_headers", KEYS, ids=KEY_IDS)
@pytest.mark.parametrize("row", HUMAN, ids=_op_id)
def test_a_human_route_with_only_an_api_key_is_401_without_effects(
    client, monkeypatch, world, probe, row, key_headers, configured_key
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)
    request = _prepare(world, row)  # el recurso existe: un 401 no se puede confundir con un 404
    probe.rebase()

    response = _send(client, request, key_headers)

    # La API key se ignora: sin JWT es 401 siempre (tambien la valida, tambien sin N8N_API_KEY: nunca 503).
    assert response.status_code == 401
    probe.assert_no_effects()
    assert probe.queried_tables == set()  # la autenticacion rechaza antes de leer ninguna tabla


@pytest.mark.parametrize("identity", IDENTITIES)
@pytest.mark.parametrize("row", HUMAN, ids=_op_id)
def test_a_valid_jwt_gets_the_same_result_with_or_without_an_api_key(client, monkeypatch, world, row, identity):
    headers = world.jwt[identity]
    baseline = _send(client, _prepare(world, row), headers)

    # El JWT solo: lo determinan sus permisos, que son los de la matriz.
    if _allowed(row, identity):
        assert baseline.status_code in (200, 201), (fmt(row.operation), identity, baseline.text)
    else:
        assert baseline.status_code == 403, (fmt(row.operation), identity, baseline.text)

    for configured_key in (SERVICE_KEY, ""):
        monkeypatch.setattr(settings, "n8n_api_key", configured_key)
        for key_headers in KEYS:
            response = _send(client, _prepare(world, row), {**headers, **key_headers})
            # Sin ambiguedad (un JWT valido nunca da 401 aqui) y exactamente el mismo resultado que con el JWT solo.
            assert response.status_code != 401
            assert _outcome(response) == _outcome(baseline), (fmt(row.operation), identity, key_headers)


# ---------------------------------------------------------------- 2. identidad de servicio


def test_the_service_key_lists_the_pending_shipments(client, service_key, world):
    response = client.get("/api/shipments", params={"status": "pending"}, headers=service_key)

    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [world.p1_id, world.p2_id]  # la cola, en orden FIFO


def test_the_service_key_lists_the_in_transit_shipments(client, service_key, world):
    response = client.get("/api/shipments", params={"status": "in_transit"}, headers=service_key)

    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [world.transit_id]


def test_the_service_key_assigns_the_next_pending_shipment(client, service_key, world, db_session):
    response = client.post(f"/api/shipments/{world.p1_id}/assign", headers=service_key)

    # Un exito de negocio real: una asignacion nueva, no un error ni un camino idempotente.
    assert response.status_code == 200
    body = response.json()
    assert body["assignment_created"] is True
    assert body["status"] == "assigned"
    assert body["vehicle_id"] is not None and body["driver_id"] is not None


def test_the_service_key_updates_the_delay_risk_of_an_in_transit_shipment(client, service_key, world, db_session):
    response = client.patch(
        f"/api/shipments/{world.transit_id}/risk", json=BODIES[("PATCH", "/api/shipments/{id}/risk")], headers=service_key
    )

    assert response.status_code == 200
    assert response.json()["delay_risk_score"] == 0.9
    db_session.expire_all()
    assert db_session.get(Shipment, uuid.UUID(world.transit_id)).delay_risk_score == 0.9


@pytest.mark.parametrize("status", [None, "assigned", "delivered", "cancelled"])
def test_the_service_key_cannot_list_other_shipments(client, service_key, world, probe, status):
    params = {} if status is None else {"status": status}

    response = client.get("/api/shipments", params=params, headers=service_key)

    # Sin filtro o con un estado distinto de pending e in_transit: 403, y sin ningun efecto ni lectura.
    assert response.status_code == 403
    probe.assert_no_effects()
    assert probe.queried_tables == set()


@pytest.mark.parametrize("credentials", [{}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}], ids=["none", "wrong", "empty"])
@pytest.mark.parametrize(
    "operation",
    [
        pytest.param(("GET", "/api/shipments", None), id="GET /api/shipments?status=pending"),
        pytest.param(("POST", "/api/shipments/{id}/assign", None), id="POST assign"),
        pytest.param(("PATCH", "/api/shipments/{id}/risk", BODIES[("PATCH", "/api/shipments/{id}/risk")]), id="PATCH risk"),
    ],
)
def test_a_rejected_service_operation_has_no_effects(client, service_key, world, probe, operation, credentials):
    method, path, body = operation
    entity = world.transit_id if path.endswith("/risk") else world.p1_id
    url = path.replace("{id}", entity)

    response = client.request(
        method, url, params={"status": "pending"} if method == "GET" else None, headers=credentials,
        **({"json": body} if body else {}),
    )

    # Rutas dobles y de servicio: sin credencial valida es 401 (la clave incorrecta o vacia no autentica).
    assert response.status_code == 401
    probe.assert_no_effects()
    assert probe.queried_tables == set()


def _entity_for(world, path):
    if path.startswith("/api/orders"):
        return str(world.order_id)
    if path.startswith("/api/shipments"):
        return world.p1_id if path.endswith("/assign") else world.transit_id
    if path.startswith("/api/vehicles"):
        return str(world.free_vehicle_id)
    if path.startswith("/api/drivers"):
        return str(world.owner_driver_id)
    raise AssertionError(f"sin recurso de ejemplo para {path}")


def test_no_fifth_operation_is_accepted_by_the_service_identity(client, service_key, world):
    """Todas las rutas protegidas registradas, por todos los metodos y todos los estados: solo cuatro se aceptan."""
    paths = sorted({route.path for route in REGISTERED if route.operation in PROTECTED_OPERATIONS})
    assert paths
    statuses = [None, *(status.value for status in OrderStatus)]
    outcomes = {}
    for path in paths:
        url = path.replace("{id}", _entity_for(world, path)) if "{id}" in path else path
        for method in METHODS:
            operation = (method, path)
            if operation == ("GET", "/api/shipments"):
                for status in statuses:
                    response = client.get(url, params={} if status is None else {"status": status}, headers=service_key)
                    outcomes[(method, path, status)] = response.status_code
                continue
            body = BODIES.get(operation)
            response = client.request(method, url, headers=service_key, **({"json": body} if body else {}))
            outcomes[(method, path, None)] = response.status_code

    for (method, path, status), code in sorted(outcomes.items(), key=str):
        operation = (method, path)
        if operation in HUMAN_OPERATIONS:
            expected = 401  # rutas humanas: la API key de servicio no autentica
        elif operation == ("GET", "/api/shipments"):
            expected = 200 if status in ("pending", "in_transit") else 403
        elif operation in PROTECTED_OPERATIONS:
            expected = 200  # assign y risk: las dos operaciones de servicio de un solo recurso
        else:
            expected = 405  # un metodo que la ruta no registra: nada llega a ejecutarse
        assert code == expected, (method, path, status, code)

    accepted = {key for key, code in outcomes.items() if code not in (401, 403, 405)}
    assert accepted == {
        ("GET", "/api/shipments", "pending"),
        ("GET", "/api/shipments", "in_transit"),
        ("POST", "/api/shipments/{id}/assign", None),
        ("PATCH", "/api/shipments/{id}/risk", None),
    }
    # Y son exactamente las cuatro que el spec declara para la identidad de servicio.
    assert accepted == {
        (op.method, op.path, op.query.split("=", 1)[1] if op.query else None) for op in SERVICE_OPERATIONS
    }
