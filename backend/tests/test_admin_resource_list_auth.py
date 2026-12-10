"""Bloque 2E-5: GET /api/vehicles y GET /api/drivers solo para admin (spec secciones 7, 10.2, 10.4 y 14).

Rutas HUMANAS (seccion 10.4): usan require_admin_identity, que reutiliza get_current_user. La API key de
servicio se ignora siempre y la identidad de servicio no tiene permiso (no hay una quinta operacion de
servicio). Cada ruta se prueba de forma independiente (todas las pruebas se parametrizan por ruta o tienen su
propia version). Matriz que fijan estas pruebas, igual para las dos rutas:

- admin: 200 con la lista de siempre; los vehiculos conservan su orden por `plate` y los conductores su orden
  por `name`; la estructura de cada elemento (VehicleOut, DriverOut) no cambia.
- driver, con y sin Driver asociado: 403, tambien cuando los datos que pediria son los de su propio vehiculo o
  su propio registro de conductor. Un 403 no filtra ningun dato del recurso.
- rol que no es admin ni driver: 403 (lista de permitidos), sin heredar permisos.
- credencial ausente o invalida: 401; API key sola (valida, invalida o vacia, con y sin N8N_API_KEY
  configurada): 401, nunca 200, 403 ni 503; JWT + API key: se evalua solo el JWT (sin ambiguedad: no es un 401
  como en las rutas dobles).
- un 401 o un 403 no tiene efectos: no modifica ninguna fila, no hace commit ni rollback explicito, no emite
  ninguna sentencia que no sea un SELECT y la autorizacion va antes de consultar el recurso: solo se lee
  `users` (el JWT); ni `vehicles` ni `drivers`.

Los escenarios son coherentes con la seccion 6: el conductor con un envio asignado esta `busy`, su vehiculo
`in_use` y el Shipment `assigned` tiene assigned_at y estimated_delivery = assigned_at + 4 h; Order.status
refleja el del Shipment. `Driver.vehicle_id` es independiente de `Shipment.vehicle_id`.

Las filas se insertan a proposito en un orden distinto del de `plate` y del de `name`: sin ORDER BY, SQLite
devolveria el orden de insercion y las pruebas de orden fallarian.

Ninguna prueba fija el orden de 422 respecto de 401 o 403 (seccion 7): estas rutas no tienen parametros.
"""

import inspect as pyinspect
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from fastapi.routing import APIRoute
from sqlalchemy import event, inspect

from app.auth import create_access_token
from app.config import settings
from app.deps import get_current_user, require_admin_identity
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
from app.routers import drivers as drivers_module
from app.routers import vehicles as vehicles_module

SERVICE_KEY = "clave-de-servicio-valida"
BASE = datetime(2026, 12, 7, 8, 0, 0)

# Las dos listas protegidas; cada prueba se parametriza por ruta para que cada una se verifique por separado.
ROUTES = ["vehicles", "drivers"]
URL = {"vehicles": "/api/vehicles", "drivers": "/api/drivers"}
# Tabla que consulta cada lista: es la que un rechazo (401 o 403) no debe leer.
TABLE = {"vehicles": "vehicles", "drivers": "drivers"}
OUT_KEYS = {
    "vehicles": {"id", "plate", "type", "capacity_kg", "status"},
    "drivers": {"id", "user_id", "name", "phone", "vehicle_id", "status"},
}
WIRING = {
    "vehicles": (vehicles_module, "/api/vehicles"),
    "drivers": (drivers_module, "/api/drivers"),
}

# Roles que no son admin ni driver (hoy el enum solo tiene esos dos): se simulan con un stub, porque la
# base solo admite los valores del enum. No incluye "admin" en minusculas: UserRole es un `str` enum y esa
# cadena es igual a UserRole.admin.
UNKNOWN_ROLES = ["auditor", "superadmin", "ADMIN", "Driver", " admin", "", None]

WHO = ["driver_with_record", "driver_without_record"]

API_KEY_HEADERS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
API_KEY_IDS = ["valid_key", "wrong_key", "empty_key"]


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_vehicle(db_session, plate, vehicle_type, capacity_kg, status):
    vehicle = Vehicle(plate=plate, type=vehicle_type, capacity_kg=capacity_kg, status=status)
    db_session.add(vehicle)
    db_session.commit()
    db_session.refresh(vehicle)
    return vehicle


def _make_driver(db_session, tag, name, status, phone=None, vehicle_id=None):
    user = _make_user(db_session, f"{tag}@example.com", UserRole.driver)
    driver = Driver(user_id=user.id, name=name, phone=phone, vehicle_id=vehicle_id, status=status)
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
    return driver


def _make_assigned_courier(db_session, tag, name, plate):
    """Conductor con un envio asignado, coherente: vehiculo `in_use`, conductor `busy`, Order y Shipment assigned."""
    vehicle = _make_vehicle(db_session, plate, VehicleType.van, 1000, VehicleStatus.in_use)
    driver = _make_driver(db_session, tag, name, DriverStatus.busy)
    order = Order(
        customer_name=f"Cliente {tag}",
        origin_address="Origen",
        destination_address="Destino",
        priority=OrderPriority.normal,
        status=OrderStatus.assigned,
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)
    shipment = Shipment(
        order_id=order.id,
        vehicle_id=vehicle.id,
        driver_id=driver.id,
        assigned_at=BASE,
        estimated_delivery=BASE + timedelta(hours=4),
        status=OrderStatus.assigned,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return SimpleNamespace(driver=driver, vehicle=vehicle, order=order, shipment=shipment)


def _bearer(user_id, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user_id))
    return {"Authorization": f"{scheme} {token}"}


def _vehicle_json(vehicle):
    """Lo que VehicleOut debe devolver de la fila: estructura y valores exactos."""
    return {
        "id": str(vehicle.id),
        "plate": vehicle.plate,
        "type": vehicle.type.value,
        "capacity_kg": vehicle.capacity_kg,
        "status": vehicle.status.value,
    }


def _driver_json(driver):
    """Lo que DriverOut debe devolver de la fila: estructura y valores exactos."""
    return {
        "id": str(driver.id),
        "user_id": str(driver.user_id),
        "name": driver.name,
        "phone": driver.phone,
        "vehicle_id": str(driver.vehicle_id) if driver.vehicle_id is not None else None,
        "status": driver.status.value,
    }


def _signature(response):
    """Todo lo que un cliente puede observar de una respuesta: codigo, cuerpo y cabeceras."""
    return response.status_code, response.json(), dict(response.headers)


def _snapshot(db_session):
    """Todas las columnas de todas las filas de users, vehicles, drivers, orders y shipments, desde la BD."""
    db_session.expire_all()
    snapshot = {}
    for model in (User, Vehicle, Driver, Order, Shipment):
        for row in db_session.query(model).all():
            snapshot[(model.__tablename__, row.id)] = {
                attr.key: getattr(row, attr.key) for attr in inspect(row).mapper.column_attrs
            }
    return snapshot


def _is_select(statement):
    return statement.lstrip().upper().startswith("SELECT")


class Probe:
    """Observa los efectos de una peticion: filas, commit, rollback, sentencias de escritura y tablas leidas.

    Las sentencias se capturan en el motor (`before_cursor_execute`), es decir, TODO lo que llega a la base de
    datos, venga del ORM o de SQL directo; los commit y rollback explicitos se cuentan sobre la sesion.
    """

    def __init__(self, db_session, counters, statements, recording):
        self._db = db_session
        self._counters = counters
        self._statements = statements
        self._recording = recording
        self.rebase()

    def snapshot(self):
        """Instantanea de las filas SIN registrar sus lecturas como sentencias de la peticion."""
        self._recording[0] = False
        try:
            return _snapshot(self._db)
        finally:
            self._recording[0] = True

    def rebase(self):
        self.before = self.snapshot()
        self._counters["commit"].clear()
        self._counters["rollback"].clear()
        self._statements.clear()

    @property
    def commits(self):
        return len(self._counters["commit"])

    @property
    def rollbacks(self):
        return len(self._counters["rollback"])

    @property
    def queried_tables(self):
        """Tablas sobre las que se emitio algun SELECT durante la peticion."""
        tables = set()
        for sql in self._statements:
            if _is_select(sql):
                tables.update(re.findall(r"(?:FROM|JOIN)\s+(\w+)", sql))
        return tables

    @property
    def write_statements(self):
        """Toda sentencia que no es un SELECT (INSERT, UPDATE, DELETE, DDL...)."""
        return [sql for sql in self._statements if not _is_select(sql)]

    def assert_no_effects(self):
        """Un 401, un 403 o una lectura: ninguna fila cambia, no hay commit ni rollback ni escrituras."""
        # Cambios pendientes en la sesion (autoflush esta desactivado en las pruebas) serian una
        # modificacion hecha antes de rechazar la peticion: expire_all() los descartaria sin verlos.
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.snapshot() == self.before
        assert self.commits == 0
        assert self.rollbacks == 0
        assert self.write_statements == []

    def assert_resource_not_consulted(self):
        """La autorizacion va antes de consultar el recurso protegido: solo se lee `users` (el JWT)."""
        assert not {"vehicles", "drivers"} & self.queried_tables
        assert self.queried_tables <= {"users"}


@pytest.fixture()
def world(db_session):
    """Un admin; un driver con Driver y un envio asignado; un driver sin Driver; vehiculos y conductores extra.

    Las cabeceras y los valores esperados se calculan aqui, una sola vez y antes de que exista el Probe: leer
    atributos de objetos expirados dentro de la prueba emitiria SELECT que contaminarian lo que el Probe
    registra de la peticion. Los vehiculos y los conductores se insertan en un orden distinto del de `plate`
    y del de `name`.
    """
    admin = _make_user(db_session, "admin-listas@example.com", UserRole.admin)
    nodriver = _make_user(db_session, "sin-driver-listas@example.com", UserRole.driver)

    courier = _make_assigned_courier(db_session, "valeria", "Valeria Soto", "PLK-250")
    available = _make_vehicle(db_session, "PLK-300", VehicleType.van, 800, VehicleStatus.available)
    maintenance = _make_vehicle(db_session, "PLK-100", VehicleType.motocarro, 200, VehicleStatus.maintenance)
    spare = _make_vehicle(db_session, "PLK-200", VehicleType.bicicleta, 30, VehicleStatus.available)
    zoraida = _make_driver(db_session, "zoraida", "Zoraida Mena", DriverStatus.available, phone="3001112233")
    andres = _make_driver(db_session, "andres", "Andres Pino", DriverStatus.offline, vehicle_id=spare.id)
    marta = _make_driver(db_session, "marta", "Marta Gil", DriverStatus.available)

    vehicles = [courier.vehicle, available, maintenance, spare]  # orden de insercion
    drivers = [courier.driver, zoraida, andres, marta]  # orden de insercion
    vehicles_json = [_vehicle_json(v) for v in vehicles]
    drivers_json = [_driver_json(d) for d in drivers]

    # Todo lo que una respuesta 403 o 401 no debe contener: ids, placas, nombres y telefonos.
    leaks = [item["id"] for item in vehicles_json + drivers_json]
    leaks += [v["plate"] for v in vehicles_json]
    leaks += [d["name"] for d in drivers_json] + ["3001112233"]

    world = SimpleNamespace(
        admin_id=admin.id,
        admin_headers=_bearer(admin.id),
        driver_user_id=courier.driver.user_id,
        driver_headers=_bearer(courier.driver.user_id),
        nodriver_headers=_bearer(nodriver.id),
        inserted_plates=[v["plate"] for v in vehicles_json],
        inserted_names=[d["name"] for d in drivers_json],
        expected={
            "vehicles": sorted(vehicles_json, key=lambda item: item["plate"]),
            "drivers": sorted(drivers_json, key=lambda item: item["name"]),
        },
        leaks=leaks,
    )
    return world


@pytest.fixture()
def probe(db_session, world, monkeypatch):
    counters = {"commit": [], "rollback": []}
    real_commit = db_session.commit
    real_rollback = db_session.rollback

    def counting_commit():
        counters["commit"].append(1)
        return real_commit()

    def counting_rollback():
        counters["rollback"].append(1)
        return real_rollback()

    monkeypatch.setattr(db_session, "commit", counting_commit)
    monkeypatch.setattr(db_session, "rollback", counting_rollback)

    statements = []
    recording = [True]
    bind = db_session.get_bind()

    def record_statement(conn, cursor, statement, parameters, context, executemany):
        if recording[0]:
            statements.append(statement)

    event.listen(bind, "before_cursor_execute", record_statement)
    try:
        yield Probe(db_session, counters, statements, recording)
    finally:
        event.remove(bind, "before_cursor_execute", record_statement)


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


def _stub_user(role, user_id=None):
    return SimpleNamespace(id=user_id or uuid.uuid4(), role=role)


def _driver_headers(world, who):
    return {"driver_with_record": world.driver_headers, "driver_without_record": world.nodriver_headers}[who]


# --------------------------------------------------------------------------------- 0. el Probe


def test_probe_detects_commits_rollbacks_writes_and_the_tables_it_reads(db_session, world, probe):
    """Control positivo: sin esto, un Probe ciego haria pasar cualquier prueba de ausencia de efectos."""
    db_session.query(Vehicle).first()
    db_session.query(Driver).first()
    assert {"vehicles", "drivers"} <= probe.queried_tables
    assert probe.write_statements == []
    probe.assert_no_effects()  # solo lecturas: no cuenta como efecto

    vehicle = db_session.query(Vehicle).filter(Vehicle.plate == "PLK-100").one()
    vehicle.status = VehicleStatus.available
    db_session.commit()
    db_session.rollback()

    assert probe.commits == 1
    assert probe.rollbacks == 1
    assert any(sql.lstrip().upper().startswith("UPDATE VEHICLES") for sql in probe.write_statements)
    assert probe.snapshot() != probe.before
    with pytest.raises(AssertionError):
        probe.assert_no_effects()


# --------------------------------------------------------------------------------- 1. admin


@pytest.mark.parametrize("route", ROUTES)
def test_admin_gets_200_with_the_current_response_structure(client, world, probe, route):
    response = client.get(URL[route], headers=world.admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 4
    # Estructura: exactamente los campos de VehicleOut o DriverOut, sin campos nuevos ni ausentes.
    assert all(set(item) == OUT_KEYS[route] for item in body)
    # Valores y orden: cada elemento es la fila tal cual.
    assert body == world.expected[route]
    # Es una lectura: no escribe nada, no hace commit ni rollback y consulta su tabla.
    probe.assert_no_effects()
    assert {"users", TABLE[route]} <= probe.queried_tables


def test_vehicles_keep_their_order_by_plate(client, world):
    # Validez de la prueba: el orden de insercion NO es el de plate (SQLite sin ORDER BY devolveria el de insercion).
    assert world.inserted_plates != sorted(world.inserted_plates)

    response = client.get("/api/vehicles", headers=world.admin_headers)

    assert response.status_code == 200
    assert [item["plate"] for item in response.json()] == ["PLK-100", "PLK-200", "PLK-250", "PLK-300"]
    assert [item["plate"] for item in response.json()] == sorted(world.inserted_plates)


def test_drivers_keep_their_order_by_name(client, world):
    # Validez de la prueba: el orden de insercion NO es el de name.
    assert world.inserted_names != sorted(world.inserted_names)

    response = client.get("/api/drivers", headers=world.admin_headers)

    assert response.status_code == 200
    assert [item["name"] for item in response.json()] == ["Andres Pino", "Marta Gil", "Valeria Soto", "Zoraida Mena"]
    assert [item["name"] for item in response.json()] == sorted(world.inserted_names)


@pytest.mark.parametrize("route", ROUTES)
def test_admin_gets_an_empty_list_when_there_are_no_rows(client, db_session, route):
    admin = _make_user(db_session, "admin-vacio-listas@example.com", UserRole.admin)

    response = client.get(URL[route], headers=_bearer(admin.id))

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("scheme", ["bearer", "BEARER"])
def test_admin_with_a_case_insensitive_bearer_scheme_is_200(client, world, route, scheme):
    response = client.get(URL[route], headers=_bearer(world.admin_id, scheme))

    assert response.status_code == 200
    assert response.json() == world.expected[route]


# --------------------------------------------------------------------------------- 2. driver


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("who", WHO)
def test_driver_is_403_without_effects(client, world, probe, who, route):
    response = client.get(URL[route], headers=_driver_headers(world, who))

    assert response.status_code == 403
    probe.assert_no_effects()
    # La autorizacion va antes de consultar el recurso protegido: ni `vehicles` ni `drivers`, solo `users`.
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
def test_driver_403_is_identical_with_and_without_driver_record(client, world, route):
    with_record = client.get(URL[route], headers=world.driver_headers)
    without_record = client.get(URL[route], headers=world.nodriver_headers)

    assert with_record.status_code == 403
    assert _signature(with_record) == _signature(without_record)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("who", WHO)
def test_driver_403_body_does_not_leak_any_row(client, world, who, route):
    # El driver con Driver asociado es dueno de un vehiculo y un envio: tampoco recibe los suyos.
    response = client.get(URL[route], headers=_driver_headers(world, who))

    assert response.status_code == 403
    assert list(response.json()) == ["detail"]
    for leaked in world.leaks:
        assert leaked not in response.text, leaked


# --------------------------------------------------------------------------------- 3. credenciales


def _expired_token(user_id):
    claims = {"sub": str(user_id), "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _signed(sub, secret=None):
    claims = {"sub": sub, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    return jwt.encode(claims, secret or settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _invalid_credentials(world):
    return {
        "garbage_token": {"Authorization": "Bearer esto-no-es-un-jwt"},
        "expired": {"Authorization": f"Bearer {_expired_token(world.admin_id)}"},
        "other_secret": {
            "Authorization": f"Bearer {_signed(str(world.admin_id), secret='secreto-ajeno-' + 'a' * 32)}"
        },
        "sub_not_uuid": {"Authorization": f"Bearer {_signed('no-es-un-uuid')}"},
        "unknown_user": {"Authorization": f"Bearer {_signed(str(uuid.uuid4()))}"},
        "bearer_without_token": {"Authorization": "Bearer"},
        "empty_authorization": {"Authorization": ""},
        "basic_scheme": {"Authorization": "Basic dXNlcjpwYXNz"},
        "token_without_scheme": {"Authorization": _signed(str(world.admin_id))},
    }


INVALID_CREDENTIAL_NAMES = [
    "garbage_token",
    "expired",
    "other_secret",
    "sub_not_uuid",
    "unknown_user",
    "bearer_without_token",
    "empty_authorization",
    "basic_scheme",
    "token_without_scheme",
]


@pytest.mark.parametrize("route", ROUTES)
def test_missing_credentials_is_401_without_effects(client, world, probe, route):
    response = client.get(URL[route])

    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_is_401_without_effects(client, world, probe, name, route):
    response = client.get(URL[route], headers=_invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer esto-no-es-un-jwt"}], ids=["missing", "invalid"])
def test_401_body_does_not_leak_any_row(client, world, headers, route):
    response = client.get(URL[route], headers=headers)

    assert response.status_code == 401
    for leaked in world.leaks:
        assert leaked not in response.text, leaked


# --------------------------------------------------------------------------------- 4. API key (rutas humanas)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_api_key_alone_is_401_never_200_403_or_503(client, monkeypatch, world, probe, configured_key, sent_key, route):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = client.get(URL[route], headers={"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana, seccion 10.4). La identidad de servicio no lista nada.
    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_admin_plus_api_key_is_evaluated_by_the_jwt_alone(
    client, monkeypatch, world, configured_key, api_key_header, route
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)
    plain = client.get(URL[route], headers=world.admin_headers)

    response = client.get(URL[route], headers={**world.admin_headers, **api_key_header})

    # Sin ambiguedad: a diferencia de las rutas dobles, JWT + API key no es un 401; se evalua el JWT. Tampoco
    # es nunca un 503, aunque el servidor no tenga N8N_API_KEY configurada.
    assert response.status_code == 200
    assert response.json() == world.expected[route]
    assert response.json() == plain.json()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_driver_plus_api_key_is_403_never_access(client, world, probe, service_key, api_key_header, who, route):
    headers = {**_driver_headers(world, who), **api_key_header}

    response = client.get(URL[route], headers=headers)

    # La API key valida no rescata a un driver ni cambia el resultado del JWT.
    assert response.status_code == 403
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
def test_jwt_driver_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key, route):
    plain = client.get(URL[route], headers=world.driver_headers)
    with_key = client.get(URL[route], headers={**world.driver_headers, **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_plus_valid_api_key_is_401(client, world, probe, service_key, name, route):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    headers = {**_invalid_credentials(world)[name], **service_key}

    assert client.get(URL[route], headers=headers).status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_route_does_not_declare_the_service_api_key_header(client, route):
    """La ruta humana no acepta X-N8N-API-Key: no figura en su operacion de OpenAPI."""
    operation = client.get("/openapi.json").json()["paths"][URL[route]]["get"]

    names = {parameter["name"].lower() for parameter in operation.get("parameters", [])}
    assert "x-n8n-api-key" not in names
    # Su seguridad declarada es el bearer de los JWT humanos y nada mas.
    assert list(operation.get("security", [{}])[0]) == ["OAuth2PasswordBearer"]
    # Ninguna parte de la operacion (parametros, seguridad, descripcion) menciona la credencial de servicio.
    assert "n8n" not in json.dumps(operation).lower()


# --------------------------------------------------------------------------------- 5. rol desconocido


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=lambda r: repr(r))
@pytest.mark.parametrize("route", ROUTES)
def test_unknown_role_is_403_without_effects(client, world, probe, role, route):
    """Lista de permitidos: un usuario autenticado que no es admin ni driver no lista vehiculos ni conductores."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = client.get(URL[route])

    assert response.status_code == 403
    probe.assert_no_effects()
    # El stub reemplaza a get_current_user, asi que no se lee ni `users`: no se consulta ninguna tabla.
    assert probe.queried_tables == set()


@pytest.mark.parametrize("role", ["auditor", None], ids=lambda r: repr(r))
@pytest.mark.parametrize("route", ROUTES)
def test_unknown_role_does_not_inherit_driver_permissions_even_with_a_driver_record(client, world, probe, role, route):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.driver_user_id)

    response = client.get(URL[route])

    assert response.status_code == 403
    probe.assert_no_effects()
    assert probe.queried_tables == set()


@pytest.mark.parametrize("route", ROUTES)
def test_unknown_role_403_is_identical_to_the_driver_403(client, world, route):
    driver_403 = client.get(URL[route], headers=world.driver_headers)
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")
    unknown_403 = client.get(URL[route])

    assert driver_403.status_code == 403
    assert _signature(unknown_403) == _signature(driver_403)


# --------------------------------------------------------------------------------- 6. la dependencia aplicada


@pytest.mark.parametrize("route", ROUTES)
def test_the_identity_dependency_of_each_list_is_require_admin_identity(route):
    module, path = WIRING[route]
    # Se lee del propio router (no de app.routes): sus APIRoute ya llevan el prefijo y no dependen de como cada
    # version de FastAPI envuelva los routers incluidos en la aplicacion.
    routes = [
        r for r in module.router.routes if isinstance(r, APIRoute) and r.path == path and "GET" in r.methods
    ]
    assert len(routes) == 1
    calls = [dependency.call for dependency in routes[0].dependant.dependencies]

    assert require_admin_identity in calls
    # La autenticacion del JWT llega solo a traves de require_admin_identity: la ruta no depende directamente de
    # get_current_user ni de ninguna otra dependencia de identidad (tampoco las de servicio).
    assert get_current_user not in calls
    identity_calls = [c for c in calls if getattr(c, "__module__", "") == "app.deps"]
    assert identity_calls == [require_admin_identity]
    assert pyinspect.signature(require_admin_identity).parameters["current_user"].default.dependency is get_current_user
