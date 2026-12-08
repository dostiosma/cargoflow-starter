"""Bloque 2E-2: GET /api/orders y GET /api/orders/{id} solo para admin (spec secciones 7, 10.2, 10.4 y 14).

Rutas HUMANAS (seccion 10.4): usan require_admin_identity, que reutiliza get_current_user. La API key de
servicio se ignora siempre y la identidad de servicio no tiene permiso. Matriz que fijan estas pruebas:

- admin: GET /api/orders -> 200; GET /api/orders/{id} -> 200, o 404 si el pedido no existe.
- driver, con y sin Driver asociado: 403 en ambas rutas. Un pedido existente (incluso uno cuyo Shipment
  es del propio conductor) y uno inexistente dan el MISMO 403: el rol se comprueba antes de consultar el
  recurso y el 404 solo lo ve un admin.
- rol que no es admin ni driver: 403 (lista de permitidos), sin heredar permisos.
- credencial ausente o invalida: 401; API key sola: 401; JWT + API key: se evalua solo el JWT (sin
  ambiguedad: no es un 401 como en las rutas dobles).
- un 403 no tiene efectos: no modifica ninguna fila, no hace commit, no publica eventos, no programa el
  aviso a n8n, no toma el punto de serializacion de la cola y ni siquiera consulta la tabla `orders`.

Los escenarios son coherentes con la seccion 6: un pedido `assigned` tiene un Shipment `assigned` con
vehiculo `in_use`, conductor `busy`, assigned_at y estimated_delivery = assigned_at + 4 h; uno `pending`
no tiene ningun dato de asignacion; Order.status refleja el del Shipment.

Ninguna prueba fija el orden de 422 respecto de 401 o 403 (seccion 7).
"""

import inspect as pyinspect
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy import event, inspect

import app.routers.orders as orders_module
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

SERVICE_KEY = "clave-de-servicio-valida"
BASE = datetime(2026, 12, 7, 8, 0, 0)

ORDER_OUT_KEYS = {
    "id",
    "customer_name",
    "origin_address",
    "destination_address",
    "priority",
    "status",
    "created_at",
}

# Roles que no son admin ni driver (hoy el enum solo tiene esos dos): se simulan con un stub, porque la
# base solo admite los valores del enum.
UNKNOWN_ROLES = ["auditor", "superadmin", "ADMIN", "Driver", " admin", "", None]


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_order(db_session, status, tag):
    """Pedido coherente en `status` con su Shipment (como lo crea POST /api/orders).

    `pending`: sin vehiculo, conductor ni datos de asignacion. `assigned`: con su propio User, Driver y
    Vehicle (vehiculo `in_use`, conductor `busy`). Devuelve (user, driver, vehicle, order, shipment).
    """
    assert status in (OrderStatus.pending, OrderStatus.assigned)
    user = driver = vehicle = None
    if status == OrderStatus.assigned:
        user = _make_user(db_session, f"{tag}@example.com", UserRole.driver)
        vehicle = Vehicle(
            plate=tag[:6].upper(),
            type=VehicleType.van,
            capacity_kg=1000,
            status=VehicleStatus.in_use,
        )
        db_session.add(vehicle)
        db_session.commit()
        db_session.refresh(vehicle)
        driver = Driver(
            user_id=user.id,
            name=f"Conductor {tag}",
            vehicle_id=None,
            status=DriverStatus.busy,
        )
        db_session.add(driver)
        db_session.commit()
        db_session.refresh(driver)

    order = Order(
        customer_name=f"Cliente {tag}",
        origin_address=f"Origen {tag}",
        destination_address=f"Destino {tag}",
        priority=OrderPriority.normal,
        status=status,
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    assigned = status == OrderStatus.assigned
    shipment = Shipment(
        order_id=order.id,
        vehicle_id=vehicle.id if assigned else None,
        driver_id=driver.id if assigned else None,
        assigned_at=BASE if assigned else None,
        estimated_delivery=BASE + timedelta(hours=4) if assigned else None,
        status=status,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return SimpleNamespace(user=user, driver=driver, vehicle=vehicle, order=order, shipment=shipment)


def _bearer(user, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user.id))
    return {"Authorization": f"{scheme} {token}"}


def _signature(response):
    """Todo lo que un cliente puede observar de una respuesta: codigo, cuerpo y cabeceras."""
    return response.status_code, response.json(), dict(response.headers)


def _snapshot(db_session):
    """Todas las columnas de todas las filas de users, orders, shipments, vehicles y drivers, desde la BD."""
    db_session.expire_all()
    snapshot = {}
    for model in (User, Order, Shipment, Vehicle, Driver):
        for row in db_session.query(model).all():
            snapshot[(model.__tablename__, row.id)] = {
                attr.key: getattr(row, attr.key) for attr in inspect(row).mapper.column_attrs
            }
    return snapshot


class Probe:
    """Observa los efectos de una peticion: filas, commit, eventos, aviso a n8n, cola y tablas consultadas."""

    def __init__(self, db_session, spies, commits, queries, recording):
        self._db = db_session
        self.spies = spies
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
        for spy in self.spies.values():
            spy.reset_mock()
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

    def assert_no_effects(self):
        """Un 401 o un 403: nada cambia, nada se publica, no hay commit ni se toma el punto de la cola."""
        # Cambios pendientes en la sesion (autoflush esta desactivado en las pruebas) serian una
        # modificacion hecha antes de rechazar la peticion: expire_all() los descartaria sin verlos.
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.snapshot() == self.before
        for name, spy in self.spies.items():
            spy.assert_not_called(), name
        assert self.commits == 0

    def assert_resource_not_consulted(self):
        """La autorizacion va antes de consultar el recurso protegido: solo se lee `users` (el JWT)."""
        assert "orders" not in self.queried_tables
        assert self.queried_tables <= {"users"}


@pytest.fixture()
def world(db_session):
    """Un admin; un driver con Driver y un pedido asignado propio; otro asignado ajeno; un pending; un driver sin Driver.

    `ghost` es un UUID sin pedido. Nunca hay mas de un Shipment activo por conductor.
    """
    admin = _make_user(db_session, "admin-lectura@example.com", UserRole.admin)
    nodriver = _make_user(db_session, "sin-driver-lectura@example.com", UserRole.driver)
    own = _make_order(db_session, OrderStatus.assigned, "propio")
    other = _make_order(db_session, OrderStatus.assigned, "ajeno")
    pending = _make_order(db_session, OrderStatus.pending, "pendiente")
    return SimpleNamespace(
        admin=admin,
        nodriver=nodriver,
        driver=own.user,
        own_order=own.order,
        other_order=other.order,
        pending_order=pending.order,
        orders=[own.order, other.order, pending.order],
        ghost=uuid.uuid4(),
    )


@pytest.fixture()
def probe(db_session, world, monkeypatch):
    spies = {
        name: MagicMock()
        for name in (
            "publish_shipment_status_changed",
            "notify_order_created",
            "acquire_queue_point",
            "apply_terminal_state",
        )
    }
    for name, spy in spies.items():
        assert hasattr(orders_module, name), name
        monkeypatch.setattr(orders_module, name, spy)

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
        yield Probe(db_session, spies, commits, queries, recording)
    finally:
        event.remove(db_session, "do_orm_execute", record_query)


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


def _stub_user(role, user_id=None):
    return SimpleNamespace(id=user_id or uuid.uuid4(), role=role)


# Las dos rutas protegidas; el detalle se prueba con pedidos existentes (de varios tipos) y uno inexistente.
ROUTES = ["list", "detail_pending", "detail_own_assigned", "detail_other_assigned", "detail_ghost"]


def _url(world, route):
    return {
        "list": "/api/orders",
        "detail_pending": f"/api/orders/{world.pending_order.id}",
        "detail_own_assigned": f"/api/orders/{world.own_order.id}",
        "detail_other_assigned": f"/api/orders/{world.other_order.id}",
        "detail_ghost": f"/api/orders/{world.ghost}",
    }[route]


# --------------------------------------------------------------------------------- 1. admin


def test_admin_lists_orders_200(client, world, probe):
    response = client.get("/api/orders", headers=_bearer(world.admin))

    assert response.status_code == 200
    body = response.json()
    assert {item["id"] for item in body} == {str(order.id) for order in world.orders}
    assert all(set(item) == ORDER_OUT_KEYS for item in body)
    # Una lectura: sin escrituras, eventos ni avisos.
    assert probe.commits == 0
    assert probe.snapshot() == probe.before
    for spy in probe.spies.values():
        spy.assert_not_called()


def test_admin_lists_orders_200_when_there_are_none(client, db_session):
    admin = _make_user(db_session, "admin-vacio@example.com", UserRole.admin)

    response = client.get("/api/orders", headers=_bearer(admin))

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("which", ["pending_order", "own_order", "other_order"])
def test_admin_gets_any_existing_order_200(client, world, which):
    order = getattr(world, which)

    response = client.get(f"/api/orders/{order.id}", headers=_bearer(world.admin))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == ORDER_OUT_KEYS
    assert body["id"] == str(order.id)
    assert body["status"] == order.status.value
    assert body["customer_name"] == order.customer_name


def test_admin_nonexistent_order_is_404(client, world, probe):
    response = client.get(f"/api/orders/{world.ghost}", headers=_bearer(world.admin))

    assert response.status_code == 404
    assert response.json() == {"detail": "Pedido no encontrado"}
    probe.assert_no_effects()


def test_admin_invalid_order_id_is_422(client, world):
    # Solo con identidad autorizada: el orden de 422 respecto de 401 y 403 no forma parte del contrato.
    response = client.get("/api/orders/no-es-un-uuid", headers=_bearer(world.admin))

    assert response.status_code == 422


def test_admin_requests_read_the_orders_table(client, world, probe):
    # Control positivo de assert_resource_not_consulted: el detector de consultas ve las de `orders`.
    client.get(f"/api/orders/{world.pending_order.id}", headers=_bearer(world.admin))

    assert {"users", "orders"} <= probe.queried_tables


# --------------------------------------------------------------------------------- 2. driver


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_driver_is_403_on_both_routes_without_effects(client, world, probe, who, route):
    user = world.driver if who == "driver_with_record" else world.nodriver

    response = client.get(_url(world, route), headers=_bearer(user))

    assert response.status_code == 403
    probe.assert_no_effects()
    # La autorizacion va antes de consultar el recurso protegido.
    probe.assert_resource_not_consulted()


def test_driver_with_driver_record_is_403_even_for_the_order_of_their_own_shipment(client, world):
    # No hay excepcion de propiedad en los pedidos (seccion 10.2): un driver no consulta pedidos.
    assert world.own_order.id is not None

    response = client.get(f"/api/orders/{world.own_order.id}", headers=_bearer(world.driver))

    assert response.status_code == 403


@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_driver_403_is_identical_for_existing_and_nonexistent_orders(client, world, probe, who):
    """El driver no puede distinguir un pedido existente de uno inexistente (ni la lista del detalle)."""
    user = world.driver if who == "driver_with_record" else world.nodriver
    signatures = [
        _signature(client.get(_url(world, route), headers=_bearer(user)))
        for route in ROUTES
    ]

    assert all(signature[0] == 403 for signature in signatures)
    assert all(signature == signatures[0] for signature in signatures)
    probe.assert_no_effects()


def test_driver_403_is_identical_with_and_without_driver_record(client, world):
    with_record = client.get(_url(world, "detail_ghost"), headers=_bearer(world.driver))
    without_record = client.get(_url(world, "detail_ghost"), headers=_bearer(world.nodriver))

    assert _signature(with_record) == _signature(without_record)


@pytest.mark.parametrize("route", ROUTES)
def test_driver_403_body_does_not_leak_any_order(client, world, route):
    response = client.get(_url(world, route), headers=_bearer(world.driver))

    assert list(response.json()) == ["detail"]
    for order in world.orders:
        for leaked in (str(order.id), order.customer_name, order.origin_address):
            assert leaked not in response.text


def test_authorization_precedes_the_resource_lookup_a_driver_never_sees_a_404(client, world):
    driver_ghost = client.get(_url(world, "detail_ghost"), headers=_bearer(world.driver))
    admin_ghost = client.get(_url(world, "detail_ghost"), headers=_bearer(world.admin))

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


@pytest.mark.parametrize("route", ROUTES)
def test_missing_credentials_is_401_without_effects(client, world, probe, route):
    response = client.get(_url(world, route))

    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_is_401_without_effects(client, world, probe, name, route):
    response = client.get(_url(world, route), headers=_invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


def test_401_is_identical_for_existing_and_nonexistent_orders(client, world):
    for headers in ({}, {"Authorization": "Bearer esto-no-es-un-jwt"}):
        signatures = [_signature(client.get(_url(world, route), headers=headers)) for route in ROUTES]

        assert signatures[0][0] == 401
        assert all(signature == signatures[0] for signature in signatures)


# --------------------------------------------------------------------------------- 4. API key (rutas humanas)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_api_key_alone_is_401_never_200_403_404_or_503(
    client, monkeypatch, world, probe, configured_key, sent_key, route
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = client.get(_url(world, route), headers={"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana, seccion 10.4). La identidad de servicio no lee pedidos.
    assert response.status_code == 401
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


API_KEY_HEADERS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
API_KEY_IDS = ["valid_key", "wrong_key", "empty_key"]


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_admin_plus_api_key_is_evaluated_by_the_jwt_alone(client, world, service_key, api_key_header):
    headers = {**_bearer(world.admin), **api_key_header}

    # Sin ambiguedad: a diferencia de las rutas dobles, JWT + API key no es un 401; se evalua el JWT.
    assert client.get("/api/orders", headers=headers).status_code == 200
    assert client.get(_url(world, "detail_pending"), headers=headers).status_code == 200
    assert client.get(_url(world, "detail_ghost"), headers=headers).status_code == 404


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_driver_plus_api_key_is_403_never_access(client, world, probe, service_key, api_key_header, who, route):
    user = world.driver if who == "driver_with_record" else world.nodriver
    headers = {**_bearer(user), **api_key_header}

    response = client.get(_url(world, route), headers=headers)

    # La API key valida no rescata a un driver ni cambia el resultado del JWT.
    assert response.status_code == 403
    probe.assert_no_effects()
    probe.assert_resource_not_consulted()


@pytest.mark.parametrize("route", ROUTES)
def test_jwt_driver_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key, route):
    plain = client.get(_url(world, route), headers=_bearer(world.driver))
    with_key = client.get(_url(world, route), headers={**_bearer(world.driver), **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_plus_valid_api_key_is_401(client, world, probe, service_key, name, route):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    headers = {**_invalid_credentials(world)[name], **service_key}

    assert client.get(_url(world, route), headers=headers).status_code == 401
    probe.assert_no_effects()


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_routes_do_not_declare_the_service_api_key_header(client):
    """Las rutas humanas no aceptan X-N8N-API-Key: no figura entre sus parametros en OpenAPI."""
    paths = client.get("/openapi.json").json()["paths"]

    for path in ("/api/orders", "/api/orders/{order_id}"):
        operation = paths[path]["get"]
        names = {parameter["name"].lower() for parameter in operation.get("parameters", [])}
        assert "x-n8n-api-key" not in names, path
        # Su seguridad declarada es el bearer de los JWT humanos y nada mas.
        assert list(operation.get("security", [{}])[0]) == ["OAuth2PasswordBearer"], path


# --------------------------------------------------------------------------------- 5. rol desconocido


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=lambda r: repr(r))
@pytest.mark.parametrize("route", ROUTES)
def test_unknown_role_is_403_on_both_routes_without_effects(client, world, probe, role, route):
    """Lista de permitidos: un usuario autenticado que no es admin ni driver no lee pedidos."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = client.get(_url(world, route))

    assert response.status_code == 403
    probe.assert_no_effects()
    # El stub reemplaza a get_current_user, asi que no se lee ni `users`: no se consulta ninguna tabla.
    assert probe.queried_tables == set()


@pytest.mark.parametrize("role", ["auditor", None], ids=lambda r: repr(r))
def test_unknown_role_does_not_inherit_driver_or_admin_permissions_even_with_a_driver_record(client, world, role):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.driver.id)

    assert client.get("/api/orders").status_code == 403
    assert client.get(_url(world, "detail_own_assigned")).status_code == 403


@pytest.mark.parametrize("route", ROUTES)
def test_unknown_role_403_is_identical_to_the_driver_403(client, world, route):
    driver_403 = client.get(_url(world, route), headers=_bearer(world.driver))
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")
    unknown_403 = client.get(_url(world, route))

    assert driver_403.status_code == 403
    assert _signature(unknown_403) == _signature(driver_403)


# --------------------------------------------------------------------------------- 6. la dependencia


def test_require_admin_identity_reuses_get_current_user():
    parameter = pyinspect.signature(require_admin_identity).parameters["current_user"]

    assert parameter.default.dependency is get_current_user
    # Solo depende de get_current_user: no lee la API key de servicio ni abre otra consulta.
    assert list(pyinspect.signature(require_admin_identity).parameters) == ["current_user"]


def test_require_admin_identity_lets_an_admin_through_and_returns_the_user():
    admin = _stub_user(UserRole.admin)

    assert require_admin_identity(admin) is admin


@pytest.mark.parametrize("role", [UserRole.driver, *UNKNOWN_ROLES], ids=lambda r: repr(r))
def test_require_admin_identity_fails_closed_for_every_other_role(role):
    with pytest.raises(HTTPException) as excinfo:
        require_admin_identity(_stub_user(role))

    assert excinfo.value.status_code == 403
    assert excinfo.value.detail == "Esta ruta esta reservada a administradores"
