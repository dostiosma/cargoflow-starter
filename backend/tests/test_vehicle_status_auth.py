"""Bloque 2E-3: PATCH /api/vehicles/{vehicle_id}/status solo para admin (spec secciones 7, 10.2, 10.4 y 14).

Ruta HUMANA (seccion 10.4): usa require_admin_identity, que reutiliza get_current_user. La API key de
servicio se ignora siempre y la identidad de servicio no tiene permiso (no hay una quinta operacion de
servicio). Matriz que fijan estas pruebas:

- admin: comportamiento normal de la ruta; un vehiculo inexistente sigue dando 404.
- driver, con y sin Driver asociado: 403, tambien para el vehiculo de su propio envio. Un vehiculo existente
  y uno inexistente dan el MISMO 403: el rol se comprueba antes de consultar el recurso y el 404 solo lo ve
  un admin.
- rol que no es admin ni driver: 403 (lista de permitidos), sin heredar permisos.
- credencial ausente o invalida: 401; API key sola: 401; JWT + API key: se evalua solo el JWT.
- un 403 no tiene efectos: no modifica ninguna fila (en particular, el vehiculo), no hace commit y ni siquiera
  consulta la tabla `vehicles`.

El spec NO define que valores de `status` acepta esta ruta (seccion 7). Las pruebas del camino de admin son de
CARACTERIZACION del comportamiento existente: parametrizan los valores del enum VehicleStatus y comprueban que
se aceptan y se persisten, sin introducir ninguna regla de negocio. Si un bloque posterior define los valores
aceptados, esas pruebas (y solo ellas) son las que deben actualizarse.

Los escenarios son coherentes con la seccion 6: un vehiculo `in_use` tiene un Shipment activo con conductor
`busy`, assigned_at y estimated_delivery = assigned_at + 4 h; los vehiculos `available` y `maintenance` no
tienen ningun envio activo.

Ninguna prueba fija el orden de 422 respecto de 401 o 403 (seccion 7).
"""

import inspect as pyinspect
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
from app.routers import vehicles as vehicles_module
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

SERVICE_KEY = "clave-de-servicio-valida"
BASE = datetime(2026, 12, 7, 8, 0, 0)

VEHICLE_OUT_KEYS = {"id", "plate", "type", "capacity_kg", "status"}

# Roles que no son admin ni driver (hoy el enum solo tiene esos dos): se simulan con un stub, porque la
# base solo admite los valores del enum.
UNKNOWN_ROLES = ["auditor", "superadmin", "ADMIN", "Driver", " admin", "", None]

TARGETS = list(VehicleStatus)


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_vehicle(db_session, plate, status):
    vehicle = Vehicle(plate=plate, type=VehicleType.van, capacity_kg=1000, status=status)
    db_session.add(vehicle)
    db_session.commit()
    db_session.refresh(vehicle)
    return vehicle


def _make_assigned_courier(db_session, tag):
    """Conductor con un envio asignado, coherente: vehiculo `in_use`, conductor `busy`, Order y Shipment assigned."""
    user = _make_user(db_session, f"{tag}@example.com", UserRole.driver)
    vehicle = _make_vehicle(db_session, tag[:6].upper(), VehicleStatus.in_use)
    driver = Driver(user_id=user.id, name=f"Conductor {tag}", vehicle_id=None, status=DriverStatus.busy)
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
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
    return SimpleNamespace(user=user, driver=driver, vehicle=vehicle, order=order, shipment=shipment)


def _bearer(user, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user.id))
    return {"Authorization": f"{scheme} {token}"}


def _patch(client, vehicle_id, target=VehicleStatus.maintenance, headers=None):
    value = target.value if isinstance(target, VehicleStatus) else target
    return client.patch(f"/api/vehicles/{vehicle_id}/status", json={"status": value}, headers=headers or {})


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


def _changes(before, after):
    """{(tabla, id): {columnas que cambiaron}} entre dos snapshots; vacio si no cambio nada."""
    assert before.keys() == after.keys(), "se crearon o eliminaron filas"
    return {
        key: {col for col in before[key] if before[key][col] != after[key][col]}
        for key in before
        if before[key] != after[key]
    }


class Probe:
    """Observa los efectos de una peticion: filas, commit y tablas consultadas."""

    def __init__(self, db_session, commits, queries, recording):
        self._db = db_session
        self._commits = commits
        self._queries = queries
        self._recording = recording
        self.rebase()

    def snapshot(self):
        """Instantanea de las filas SIN registrar sus lecturas como consultas de la peticion."""
        self._recording[0] = False
        try:
            return _snapshot(self._db)
        finally:
            self._recording[0] = True

    def rebase(self):
        self.before = self.snapshot()
        self._commits.clear()
        self._queries.clear()

    @property
    def commits(self):
        return len(self._commits)

    @property
    def queried_tables(self):
        """Tablas sobre las que se emitio algun SELECT durante la peticion."""
        tables = set()
        for sql in self._queries:
            tables.update(re.findall(r"(?:FROM|JOIN) (\w+)", sql))
        return tables

    def changes(self):
        return _changes(self.before, self.snapshot())

    def assert_no_effects(self):
        """Un 401 o un 403: ninguna fila cambia y no hay commit."""
        # Cambios pendientes en la sesion (autoflush esta desactivado en las pruebas) serian una
        # modificacion hecha antes de rechazar la peticion: expire_all() los descartaria sin verlos.
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.changes() == {}
        assert self.commits == 0

    def assert_resource_not_consulted(self):
        """La autorizacion va antes de consultar el recurso protegido: solo se lee `users` (el JWT)."""
        assert "vehicles" not in self.queried_tables
        assert self.queried_tables <= {"users"}


@pytest.fixture()
def world(db_session):
    """Un admin; un driver con Driver y un envio asignado (su vehiculo esta `in_use`); un driver sin Driver;
    un vehiculo `available` y uno `maintenance` sin envios.

    `ghost` es un UUID sin vehiculo. Nunca hay mas de un Shipment activo por conductor.
    """
    admin = _make_user(db_session, "admin-vehiculos@example.com", UserRole.admin)
    nodriver = _make_user(db_session, "sin-driver-vehiculos@example.com", UserRole.driver)
    courier = _make_assigned_courier(db_session, "conductor")
    available = _make_vehicle(db_session, "DISP-01", VehicleStatus.available)
    maintenance = _make_vehicle(db_session, "TALL-01", VehicleStatus.maintenance)
    return SimpleNamespace(
        admin=admin,
        nodriver=nodriver,
        driver=courier.user,
        courier=courier,
        available_vehicle=available,
        maintenance_vehicle=maintenance,
        in_use_vehicle=courier.vehicle,
        ghost=uuid.uuid4(),
    )


@pytest.fixture()
def probe(db_session, world, monkeypatch):
    commits = []
    real_commit = db_session.commit

    def counting_commit():
        commits.append(1)
        return real_commit()

    monkeypatch.setattr(db_session, "commit", counting_commit)

    queries = []
    recording = [True]

    def record_query(orm_execute_state):
        if recording[0] and orm_execute_state.is_select:
            queries.append(str(orm_execute_state.statement))

    event.listen(db_session, "do_orm_execute", record_query)
    try:
        yield Probe(db_session, commits, queries, recording)
    finally:
        event.remove(db_session, "do_orm_execute", record_query)


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


def _stub_user(role, user_id=None):
    return SimpleNamespace(id=user_id or uuid.uuid4(), role=role)


# Los cuatro vehiculos con los que se prueba la ruta: tres existentes (de estados distintos, uno de ellos el
# del propio envio del driver) y uno inexistente.
VEHICLES = ["available", "maintenance", "in_use_own", "ghost"]


def _vehicle_id(world, name):
    return {
        "available": world.available_vehicle.id,
        "maintenance": world.maintenance_vehicle.id,
        "in_use_own": world.in_use_vehicle.id,
        "ghost": world.ghost,
    }[name]


def _persisted_status(db_session, vehicle_id):
    db_session.expire_all()
    return db_session.query(Vehicle).filter(Vehicle.id == vehicle_id).one().status


# --------------------------------------------------------------------------------- 1. admin


@pytest.mark.parametrize("target", TARGETS, ids=lambda s: s.value)
def test_admin_updates_vehicle_status_and_it_is_persisted(client, db_session, world, probe, target):
    # Caracterizacion del comportamiento existente (el spec no define los valores aceptados): el vehiculo
    # parte de un estado distinto de `target` y la ruta lo cambia, sin reglas nuevas.
    start = next(s for s in (VehicleStatus.available, VehicleStatus.maintenance) if s != target)
    vehicle = _make_vehicle(db_session, f"ADM-{target.value[:3].upper()}", start)
    probe.rebase()

    response = _patch(client, vehicle.id, target, _bearer(world.admin))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == VEHICLE_OUT_KEYS
    assert body["id"] == str(vehicle.id)
    assert body["status"] == target.value
    assert _persisted_status(db_session, vehicle.id) == target
    # Cambia solo la columna `status` de ese vehiculo; nada mas, y un unico commit (comportamiento existente).
    assert probe.changes() == {("vehicles", vehicle.id): {"status"}}
    assert probe.commits == 1


def test_admin_update_does_not_touch_assignment_or_release_anything(client, db_session, world, probe):
    # El vehiculo `in_use` de un envio asignado: la ruta solo cambia su estado. No libera al conductor, no toca
    # el Shipment ni el Order (la asignacion y la liberacion son del flujo transaccional, seccion 6).
    response = _patch(client, world.in_use_vehicle.id, VehicleStatus.maintenance, _bearer(world.admin))

    assert response.status_code == 200
    assert response.json()["status"] == "maintenance"
    assert probe.changes() == {("vehicles", world.in_use_vehicle.id): {"status"}}


@pytest.mark.parametrize("target", TARGETS, ids=lambda s: s.value)
def test_admin_nonexistent_vehicle_is_404_without_effects(client, world, probe, target):
    response = _patch(client, world.ghost, target, _bearer(world.admin))

    assert response.status_code == 404
    assert response.json() == {"detail": "Vehiculo no encontrado"}
    probe.assert_no_effects()


@pytest.mark.parametrize("payload", [{"status": "enviado"}, {"status": "IN_USE"}, {"status": ""}, {}])
def test_admin_invalid_body_is_422_without_effects(client, world, probe, payload):
    # Solo con identidad autorizada: el orden de 422 respecto de 401 y 403 no forma parte del contrato.
    response = client.patch(
        f"/api/vehicles/{world.available_vehicle.id}/status", json=payload, headers=_bearer(world.admin)
    )

    assert response.status_code == 422
    probe.assert_no_effects()


def test_admin_invalid_vehicle_id_is_422(client, world):
    response = client.patch(
        "/api/vehicles/no-es-un-uuid/status", json={"status": "maintenance"}, headers=_bearer(world.admin)
    )

    assert response.status_code == 422


def test_admin_requests_read_the_vehicles_table(client, world, probe):
    # Control positivo de assert_resource_not_consulted: el detector de consultas ve las de `vehicles`.
    _patch(client, world.available_vehicle.id, VehicleStatus.maintenance, _bearer(world.admin))

    assert {"users", "vehicles"} <= probe.queried_tables


# --------------------------------------------------------------------------------- 2. driver


@pytest.mark.parametrize("target", TARGETS, ids=lambda s: s.value)
@pytest.mark.parametrize("vehicle", VEHICLES)
@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_driver_is_403_without_effects(client, world, probe, who, vehicle, target):
    user = world.driver if who == "driver_with_record" else world.nodriver

    response = _patch(client, _vehicle_id(world, vehicle), target, _bearer(user))

    assert response.status_code == 403
    probe.assert_no_effects()
    # La autorizacion va antes de consultar el recurso protegido.
    probe.assert_resource_not_consulted()


def test_driver_with_driver_record_cannot_change_the_status_of_their_own_assigned_vehicle(
    client, db_session, world
):
    before = _persisted_status(db_session, world.in_use_vehicle.id)

    response = _patch(client, world.in_use_vehicle.id, VehicleStatus.maintenance, _bearer(world.driver))

    assert response.status_code == 403
    assert before == VehicleStatus.in_use
    assert _persisted_status(db_session, world.in_use_vehicle.id) == VehicleStatus.in_use


@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_driver_403_is_identical_for_existing_and_nonexistent_vehicles(client, world, probe, who):
    """El driver no puede distinguir un vehiculo existente de uno inexistente (ni un valor de estado de otro)."""
    user = world.driver if who == "driver_with_record" else world.nodriver
    signatures = [
        _signature(_patch(client, _vehicle_id(world, vehicle), target, _bearer(user)))
        for vehicle in VEHICLES
        for target in TARGETS
    ]

    assert all(signature[0] == 403 for signature in signatures)
    assert all(signature == signatures[0] for signature in signatures)
    probe.assert_no_effects()


def test_driver_403_is_identical_with_and_without_driver_record(client, world):
    with_record = _patch(client, world.ghost, VehicleStatus.maintenance, _bearer(world.driver))
    without_record = _patch(client, world.ghost, VehicleStatus.maintenance, _bearer(world.nodriver))

    assert _signature(with_record) == _signature(without_record)


@pytest.mark.parametrize("vehicle", VEHICLES)
def test_driver_403_body_does_not_leak_any_vehicle(client, world, vehicle):
    response = _patch(client, _vehicle_id(world, vehicle), VehicleStatus.maintenance, _bearer(world.driver))

    assert list(response.json()) == ["detail"]
    for leaked in (
        world.available_vehicle.id,
        world.available_vehicle.plate,
        world.maintenance_vehicle.id,
        world.maintenance_vehicle.plate,
        world.in_use_vehicle.id,
        world.in_use_vehicle.plate,
    ):
        assert str(leaked) not in response.text


def test_authorization_precedes_the_resource_lookup_a_driver_never_sees_a_404(client, world):
    driver_ghost = _patch(client, world.ghost, VehicleStatus.maintenance, _bearer(world.driver))
    admin_ghost = _patch(client, world.ghost, VehicleStatus.maintenance, _bearer(world.admin))

    assert driver_ghost.status_code == 403
    assert admin_ghost.status_code == 404


# --------------------------------------------------------------------------------- 3. credenciales


def _expired_token(user):
    claims = {"sub": str(user.id), "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _signed(sub, secret=None):
    claims = {"sub": sub, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    return jwt.encode(claims, secret or settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _invalid_credentials(world):
    return {
        "garbage_token": {"Authorization": "Bearer esto-no-es-un-jwt"},
        "expired": {"Authorization": f"Bearer {_expired_token(world.admin)}"},
        "other_secret": {
            "Authorization": f"Bearer {_signed(str(world.admin.id), secret='secreto-ajeno-' + 'a' * 32)}"
        },
        "sub_not_uuid": {"Authorization": f"Bearer {_signed('no-es-un-uuid')}"},
        "unknown_user": {"Authorization": f"Bearer {_signed(str(uuid.uuid4()))}"},
        "bearer_without_token": {"Authorization": "Bearer"},
        "empty_authorization": {"Authorization": ""},
        "basic_scheme": {"Authorization": "Basic dXNlcjpwYXNz"},
        "token_without_scheme": {"Authorization": _signed(str(world.admin.id))},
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


@pytest.mark.parametrize("vehicle", VEHICLES)
def test_missing_credentials_is_401_without_effects(client, world, probe, vehicle):
    response = _patch(client, _vehicle_id(world, vehicle))

    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("vehicle", VEHICLES)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_is_401_without_effects(client, world, probe, name, vehicle):
    response = _patch(client, _vehicle_id(world, vehicle), headers=_invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


def test_401_is_identical_for_existing_and_nonexistent_vehicles(client, world):
    for headers in ({}, {"Authorization": "Bearer esto-no-es-un-jwt"}):
        signatures = [_signature(_patch(client, _vehicle_id(world, v), headers=headers)) for v in VEHICLES]

        assert signatures[0][0] == 401
        assert all(signature == signatures[0] for signature in signatures)


# --------------------------------------------------------------------------------- 4. API key (ruta humana)


@pytest.mark.parametrize("vehicle", VEHICLES)
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_api_key_alone_is_401_never_200_403_404_or_503(
    client, monkeypatch, world, probe, configured_key, sent_key, vehicle
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _patch(client, _vehicle_id(world, vehicle), headers={"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana, seccion 10.4). La identidad de servicio no cambia el
    # estado de los vehiculos: no hay una quinta operacion de servicio.
    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


API_KEY_HEADERS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
API_KEY_IDS = ["valid_key", "wrong_key", "empty_key"]


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_admin_plus_api_key_is_evaluated_by_the_jwt_alone(client, db_session, world, service_key, api_key_header):
    headers = {**_bearer(world.admin), **api_key_header}

    # Sin ambiguedad: JWT + API key no es un 401; se evalua el JWT y el admin tiene acceso.
    updated = _patch(client, world.available_vehicle.id, VehicleStatus.maintenance, headers)
    missing = _patch(client, world.ghost, VehicleStatus.maintenance, headers)

    assert updated.status_code == 200
    assert updated.json()["status"] == "maintenance"
    assert _persisted_status(db_session, world.available_vehicle.id) == VehicleStatus.maintenance
    assert missing.status_code == 404


@pytest.mark.parametrize("vehicle", VEHICLES)
@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_driver_plus_api_key_is_403_never_access(client, world, probe, service_key, api_key_header, who, vehicle):
    user = world.driver if who == "driver_with_record" else world.nodriver
    headers = {**_bearer(user), **api_key_header}

    response = _patch(client, _vehicle_id(world, vehicle), headers=headers)

    # La API key valida no rescata a un driver ni cambia el resultado del JWT.
    assert response.status_code == 403
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("vehicle", VEHICLES)
def test_jwt_driver_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key, vehicle):
    plain = _patch(client, _vehicle_id(world, vehicle), headers=_bearer(world.driver))
    with_key = _patch(client, _vehicle_id(world, vehicle), headers={**_bearer(world.driver), **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("vehicle", VEHICLES)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_plus_valid_api_key_is_401(client, world, probe, service_key, name, vehicle):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    headers = {**_invalid_credentials(world)[name], **service_key}

    assert _patch(client, _vehicle_id(world, vehicle), headers=headers).status_code == 401
    probe.assert_no_effects()


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_route_does_not_declare_the_service_api_key_header(client):
    """La ruta humana no acepta X-N8N-API-Key: no figura entre sus parametros en OpenAPI."""
    operation = client.get("/openapi.json").json()["paths"]["/api/vehicles/{vehicle_id}/status"]["patch"]

    names = {parameter["name"].lower() for parameter in operation.get("parameters", [])}
    assert "x-n8n-api-key" not in names
    # Su seguridad declarada es el bearer de los JWT humanos y nada mas.
    assert list(operation.get("security", [{}])[0]) == ["OAuth2PasswordBearer"]


# --------------------------------------------------------------------------------- 5. rol desconocido


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=lambda r: repr(r))
@pytest.mark.parametrize("vehicle", VEHICLES)
def test_unknown_role_is_403_without_effects(client, world, probe, role, vehicle):
    """Lista de permitidos: un usuario autenticado que no es admin ni driver no cambia el estado de un vehiculo."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = _patch(client, _vehicle_id(world, vehicle), VehicleStatus.maintenance)

    assert response.status_code == 403
    probe.assert_no_effects()
    # El stub reemplaza a get_current_user, asi que no se lee ni `users`: no se consulta ninguna tabla.
    assert probe.queried_tables == set()


@pytest.mark.parametrize("role", ["auditor", None], ids=lambda r: repr(r))
def test_unknown_role_does_not_inherit_driver_permissions_even_with_a_driver_record(client, world, probe, role):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.driver.id)

    assert _patch(client, world.in_use_vehicle.id, VehicleStatus.maintenance).status_code == 403
    probe.assert_no_effects()


@pytest.mark.parametrize("vehicle", VEHICLES)
def test_unknown_role_403_is_identical_to_the_driver_403(client, world, vehicle):
    driver_403 = _patch(client, _vehicle_id(world, vehicle), headers=_bearer(world.driver))
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")
    unknown_403 = _patch(client, _vehicle_id(world, vehicle))

    assert driver_403.status_code == 403
    assert _signature(unknown_403) == _signature(driver_403)


# --------------------------------------------------------------------------------- 6. la dependencia aplicada


def test_update_vehicle_status_uses_require_admin_identity():
    # Se lee del propio router (no de app.routes): sus APIRoute ya llevan el prefijo y no dependen de como cada
    # version de FastAPI envuelva los routers incluidos en la aplicacion.
    route = next(
        r
        for r in vehicles_module.router.routes
        if isinstance(r, APIRoute) and r.path == "/api/vehicles/{vehicle_id}/status" and "PATCH" in r.methods
    )
    calls = [dependency.call for dependency in route.dependant.dependencies]

    assert require_admin_identity in calls
    # La autenticacion del JWT llega solo a traves de require_admin_identity: la ruta no depende directamente de
    # get_current_user ni de ninguna otra dependencia de identidad.
    assert get_current_user not in calls
    identity_calls = [c for c in calls if getattr(c, "__module__", "") == "app.deps"]
    assert identity_calls == [require_admin_identity]
    assert pyinspect.signature(require_admin_identity).parameters["current_user"].default.dependency is get_current_user
