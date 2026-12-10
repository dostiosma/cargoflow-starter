"""Bloque 2E-6: un rol desconocido no obtiene acceso a ninguna ruta protegida (spec secciones 7, 10.2, 10.4, 14).

Un usuario autenticado cuyo rol no es `admin` ni `driver` (hoy el enum solo tiene esos dos valores, asi que
la prueba simula el rol: la base no puede almacenarlo) recibe 403 en TODA ruta protegida de la matriz, sin
heredar los permisos de admin ni de driver. Este modulo fija tres cosas:

1. GET /api/auth/me: lista de permitidos (admin y driver). Admin y driver conservan su respuesta, incluido
   `driver_id: null` cuando no tienen Driver asociado (un driver sin Driver SI puede consultar /me); un rol
   desconocido recibe 403 antes de consultar Driver.
2. GET /api/drivers/{id}/shipments: admin consulta cualquier Driver (200, o 404 si no existe); driver, solo el
   suyo (propiedad antes que existencia: ajeno, inexistente o sin Driver asociado es 403); cualquier otro rol,
   403 inmediato ANTES de consultar drivers o shipments y con el mismo resultado observable exista o no el
   Driver. La ruta no es solo admin. La consulta, el orden y la serializacion no cambian.
3. Recorrido transversal (seccion 14): todas las rutas protegidas implementadas de la matriz de la seccion 10.2,
   con cada rol desconocido, con un {id} existente y con uno inexistente en las rutas con {id}: 403, sin
   modificar datos (ninguna fila, ningun commit ni rollback, ninguna sentencia que no sea un SELECT), sin
   publicar eventos ni avisos a n8n, sin tomar el punto de serializacion, sin filtrar ningun dato y sin leer
   ninguna tabla.

Simulacion del rol. En las rutas humanas se reemplaza get_current_user con app.dependency_overrides. Las rutas
dobles y de servicio (GET /api/shipments, POST /api/shipments/{id}/assign y PATCH /api/shipments/{id}/risk)
no usan get_current_user: llaman a authenticate_jwt_user dentro de su dependencia (no es un Depends), asi que
ahi se sustituye authenticate_jwt_user en app.deps y se envia una cabecera Authorization con forma de JWT. En
ambos casos el usuario simulado es completo (id, email y rol), de modo que un fallo nunca se debe a un stub
incompleto, y un control positivo comprueba que el mismo mecanismo con rol admin si autentica.

No cubre (se reporta aparte): la prueba que compara las rutas registradas en la aplicacion con la matriz y con
las operaciones de la seccion 7. Esa comparacion exige decidir cuales son las rutas publicas y de
infraestructura, y no se inventan aqui rutas ni permisos.

Ninguna prueba fija el orden de 422 respecto de 401 o 403 (seccion 10.4).
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import event, inspect

from app import deps as deps_module
from app import events as events_module
from app import n8n_client, operating_day
from app.auth import create_access_token
from app.config import settings
from app.database import get_db
from app.deps import get_current_user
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

# Reloj fijo: 10:00 en Bogota (UTC-5) del 7 de octubre de 2026. Dia operativo en curso:
# [2026-10-07 05:00Z, 2026-10-08 05:00Z), con fechas UTC sin zona, igual que las columnas.
NOW = datetime(2026, 10, 7, 15, 0, tzinfo=timezone.utc)
ASSIGNED = datetime(2026, 10, 7, 13, 0)
DELIVERED_TODAY = datetime(2026, 10, 7, 12, 0)
DELIVERED_YESTERDAY = datetime(2026, 10, 6, 12, 0)

# Roles que no son admin ni driver: se simulan con un stub, porque la base solo admite los valores del enum.
# No incluye "admin" ni "driver" en minusculas: UserRole es un `str` enum y esas cadenas SON esos roles.
UNKNOWN_ROLES = ["auditor", "superadmin", "ADMIN", "Driver", " admin", "", None]

ME_KEYS = {"id", "email", "role", "driver_id"}
ROUTE_KEYS = {"id", "status", "assigned_at", "estimated_delivery", "actual_delivery", "order"}
# Texto del 403 de la ruta del conductor ANTES de este bloque: no cambia para el driver.
DRIVER_ROUTE_FORBIDDEN_DETAIL = "No tiene permiso para consultar la ruta de este conductor"

API_KEY_HEADERS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
API_KEY_IDS = ["valid_key", "wrong_key", "empty_key"]


def _role_id(role):
    return repr(role)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(operating_day, "utc_now", lambda: NOW)


@pytest.fixture()
def client(db_session):
    """Como el `client` de conftest, pero un error no controlado del servidor es una respuesta 500.

    Con el cliente por defecto una excepcion del endpoint se relanza en la prueba y el fallo parece un error
    del cliente. Aqui se ve como `500 != 403`, que es lo que ocurre de verdad con un rol sin autorizar.
    """

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_driver(db_session, user, name, status=DriverStatus.available):
    driver = Driver(user_id=user.id, name=name, status=status)
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
    return driver


def _make_vehicle(db_session, plate, status):
    vehicle = Vehicle(plate=plate, type=VehicleType.van, capacity_kg=1000, status=status)
    db_session.add(vehicle)
    db_session.commit()
    db_session.refresh(vehicle)
    return vehicle


def _make_shipment(db_session, tag, status, driver=None, vehicle=None, assigned_at=None, actual_delivery=None):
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
    shipment = Shipment(
        order_id=order.id,
        vehicle_id=vehicle.id if vehicle is not None else None,
        driver_id=driver.id if driver is not None else None,
        assigned_at=assigned_at,
        estimated_delivery=assigned_at + timedelta(hours=4) if assigned_at is not None else None,
        actual_delivery=actual_delivery,
        status=status,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return order, shipment


def _bearer(user_id, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user_id))
    return {"Authorization": f"{scheme} {token}"}


def _stub_user(role, user_id=None):
    """Usuario autenticado simulado, COMPLETO: lo usan /auth/me (email) y los controles de propiedad (id)."""
    return SimpleNamespace(id=user_id or uuid.uuid4(), email="simulado@example.com", role=role)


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
    """Observa los efectos de una peticion: filas, commit, rollback, sentencias, eventos y tablas leidas.

    Las sentencias se capturan en el motor (`before_cursor_execute`): TODO lo que llega a la base de datos, venga
    del ORM o de SQL directo. Los commit y rollback explicitos se cuentan sobre la sesion. Los efectos externos
    (evento Redis, aviso HTTP a n8n, tarea en segundo plano, punto de serializacion FIFO, estado terminal) se
    registran en `effects`.
    """

    def __init__(self, db_session, counters, statements, recording, effects):
        self._db = db_session
        self._counters = counters
        self._statements = statements
        self._recording = recording
        self.effects = effects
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
        self.effects.clear()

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
        """Ninguna fila cambia; ni commit, rollback ni escrituras; ni eventos, avisos ni punto FIFO."""
        # Cambios pendientes en la sesion (autoflush esta desactivado en las pruebas) serian una
        # modificacion hecha antes de rechazar la peticion: expire_all() los descartaria sin verlos.
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.snapshot() == self.before
        assert self.commits == 0
        assert self.rollbacks == 0
        assert self.write_statements == []
        assert self.effects == []


@pytest.fixture()
def world(db_session):
    """Admin (con y sin Driver), drivers con y sin Driver asociado, rutas, un pedido pendiente y recursos libres.

    - `own`: Valeria, con la ruta [a3 (entregado hoy), a1 (assigned), a2 (in_transit)] ordenada por assigned_at;
      a4 (entregado ayer) queda fuera del dia operativo.
    - `other`: Zoraida, con el envio b1; un envio ajeno no debe aparecer nunca en la ruta de Valeria.
    - un pedido y un Shipment `pending` con un vehiculo y un conductor libres: si una asignacion o una
      cancelacion se ejecutara de verdad, cambiaria algo visible.

    Los valores esperados, las cabeceras y los ids se calculan aqui, antes de que exista el Probe: leer atributos
    de objetos expirados dentro de la prueba emitiria SELECT que contaminarian lo que el Probe registra.
    """
    admin = _make_user(db_session, "admin-2e6@example.com", UserRole.admin)
    admin_with_driver_user = _make_user(db_session, "admin-con-driver-2e6@example.com", UserRole.admin)
    admin_driver = _make_driver(db_session, admin_with_driver_user, "Admin Conductor", DriverStatus.offline)
    nodriver = _make_user(db_session, "sin-driver-2e6@example.com", UserRole.driver)

    own_user = _make_user(db_session, "valeria-2e6@example.com", UserRole.driver)
    own = _make_driver(db_session, own_user, "Valeria Soto", DriverStatus.busy)
    other_user = _make_user(db_session, "zoraida-2e6@example.com", UserRole.driver)
    other = _make_driver(db_session, other_user, "Zoraida Mena", DriverStatus.busy)
    free_user = _make_user(db_session, "marta-2e6@example.com", UserRole.driver)
    free_driver = _make_driver(db_session, free_user, "Marta Gil", DriverStatus.available)

    van_a1 = _make_vehicle(db_session, "PLK-250", VehicleStatus.in_use)
    van_a2 = _make_vehicle(db_session, "PLK-260", VehicleStatus.in_use)
    van_b = _make_vehicle(db_session, "PLK-300", VehicleStatus.in_use)
    free_vehicle = _make_vehicle(db_session, "PLK-100", VehicleStatus.available)

    _, a1 = _make_shipment(db_session, "a1", OrderStatus.assigned, own, van_a1, ASSIGNED)
    _, a2 = _make_shipment(db_session, "a2", OrderStatus.in_transit, own, van_a2, ASSIGNED + timedelta(hours=1))
    _, a3 = _make_shipment(
        db_session, "a3", OrderStatus.delivered, own, None, ASSIGNED - timedelta(hours=2), DELIVERED_TODAY
    )
    _, a4 = _make_shipment(
        db_session, "a4", OrderStatus.delivered, own, None, ASSIGNED - timedelta(hours=30), DELIVERED_YESTERDAY
    )
    _, b1 = _make_shipment(db_session, "b1", OrderStatus.assigned, other, van_b, ASSIGNED + timedelta(hours=2))
    pending_order, pending = _make_shipment(db_session, "pendiente", OrderStatus.pending)

    # Todo lo que una respuesta 403 o 401 no debe contener: ids, nombres, emails, placas y datos de las rutas.
    rows = [admin, admin_with_driver_user, admin_driver, nodriver, own_user, own, other_user, other]
    rows += [free_user, free_driver, van_a1, van_a2, van_b, free_vehicle, a1, a2, a3, a4, b1, pending, pending_order]
    leaks = [str(row.id) for row in rows]
    leaks += [str(s.order_id) for s in (a1, a2, a3, a4, b1, pending)]
    leaks += ["Valeria Soto", "Zoraida Mena", "Marta Gil", "Admin Conductor", "PLK-250", "PLK-100"]
    leaks += ["valeria-2e6@example.com", "admin-2e6@example.com", "Cliente a1", "Origen a1", "Destino a1"]
    leaks += ["Cliente b1", "Cliente pendiente"]

    return SimpleNamespace(
        admin_id=admin.id,
        admin_email=admin.email,
        admin_headers=_bearer(admin.id),
        admin_driver_id=admin_driver.id,
        admin_with_driver_headers=_bearer(admin_with_driver_user.id),
        admin_with_driver_email=admin_with_driver_user.email,
        nodriver_id=nodriver.id,
        nodriver_headers=_bearer(nodriver.id),
        nodriver_email=nodriver.email,
        own_user_id=own_user.id,
        own_driver_id=own.id,
        own_headers=_bearer(own_user.id),
        own_email=own_user.email,
        other_driver_id=other.id,
        other_headers=_bearer(other_user.id),
        ghost_id=uuid.uuid4(),
        expected_route=[str(a3.id), str(a1.id), str(a2.id)],
        excluded_from_route=[str(a4.id), str(b1.id)],
        entity_ids={
            "order": pending_order.id,
            "shipment": pending.id,
            "vehicle": free_vehicle.id,
            "driver": other.id,
        },
        leaks=leaks,
    )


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
    effects = []
    bind = db_session.get_bind()

    def record_statement(conn, cursor, statement, parameters, context, executemany):
        if recording[0]:
            statements.append(statement)

    # Efectos de las operaciones de escritura: se conservan sus funciones reales (envueltas), de modo que si un 403
    # dejara pasar una operacion se veria tanto en `effects` como en las filas. getattr falla en voz alta si un
    # nombre cambia, en vez de dejar un espia que no espia nada.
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

    # Y los puntos de salida: el cliente Redis de los eventos y el POST HTTP del aviso a n8n no salen a ninguna red.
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

    event.listen(bind, "before_cursor_execute", record_statement)
    try:
        yield Probe(db_session, counters, statements, recording, effects)
    finally:
        event.remove(bind, "before_cursor_execute", record_statement)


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
]


def _route_url(driver_id):
    return f"/api/drivers/{driver_id}/shipments"


# --------------------------------------------------------------------------------- 0. el Probe


def test_probe_detects_queries_writes_commits_rollbacks_and_external_effects(db_session, world, probe):
    """Control positivo: sin esto, un Probe ciego haria pasar cualquier prueba de ausencia de efectos."""
    db_session.query(Driver).first()
    db_session.query(Shipment).first()
    assert {"drivers", "shipments"} <= probe.queried_tables
    assert probe.write_statements == []
    probe.assert_no_effects()  # solo lecturas: no cuenta como efecto

    # Una escritura real, con commit y rollback explicitos.
    driver = db_session.query(Driver).filter(Driver.name == "Marta Gil").one()
    driver.status = DriverStatus.offline
    db_session.commit()
    db_session.rollback()
    assert probe.commits == 1
    assert probe.rollbacks == 1
    assert any(sql.lstrip().upper().startswith("UPDATE DRIVERS") for sql in probe.write_statements)
    assert probe.snapshot() != probe.before
    with pytest.raises(AssertionError):
        probe.assert_no_effects()

    # Los espias de efectos externos registran de verdad: el punto FIFO, un evento, un aviso y una tarea.
    probe.rebase()
    orders_module.acquire_queue_point(db_session)
    events_module.publish_shipment_status_changed(uuid.uuid4(), OrderStatus.in_transit)
    n8n_client.httpx2.post("http://n8n.invalid/webhook")
    BackgroundTasks().add_task(lambda: None)
    assert set(probe.effects) == {
        "app.routers.orders.acquire_queue_point",
        "redis.from_url",
        "httpx2.post",
        "BackgroundTasks.add_task",
    }
    with pytest.raises(AssertionError):
        probe.assert_no_effects()


# --------------------------------------------------------------------------------- 1. GET /api/auth/me


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=_role_id)
def test_me_unknown_role_is_403_without_reading_driver_or_changing_anything(client, world, probe, role):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = client.get("/api/auth/me")

    assert response.status_code == 403
    assert list(response.json()) == ["detail"]
    probe.assert_no_effects()
    # El rol se decide ANTES de consultar Driver (y el stub reemplaza la lectura de users): no se lee ninguna tabla.
    assert "drivers" not in probe.queried_tables
    assert probe.queried_tables == set()


@pytest.mark.parametrize("role", ["auditor", "Driver", None], ids=_role_id)
def test_me_unknown_role_with_a_driver_record_does_not_inherit_the_driver_context(client, world, probe, role):
    """El rol desconocido de un usuario que SI tiene Driver asociado tampoco recibe su driver_id."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.own_user_id)

    response = client.get("/api/auth/me")

    assert response.status_code == 403
    assert str(world.own_driver_id) not in response.text
    probe.assert_no_effects()
    assert probe.queried_tables == set()


def test_me_403_is_identical_for_every_unknown_role(client, world):
    signatures = []
    for role in UNKNOWN_ROLES:
        app.dependency_overrides[get_current_user] = lambda role=role: _stub_user(role)
        signatures.append(_signature(client.get("/api/auth/me")))

    assert signatures[0][0] == 403
    assert all(signature == signatures[0] for signature in signatures)


def test_me_admin_without_driver_keeps_its_response_and_driver_id_null(client, world, probe):
    response = client.get("/api/auth/me", headers=world.admin_headers)

    assert response.status_code == 200
    assert response.json() == {
        "id": str(world.admin_id),
        "email": world.admin_email,
        "role": "admin",
        "driver_id": None,
    }
    assert set(response.json()) == ME_KEYS
    probe.assert_no_effects()


def test_me_admin_with_a_driver_record_keeps_its_driver_id(client, world, probe):
    response = client.get("/api/auth/me", headers=world.admin_with_driver_headers)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == ME_KEYS
    assert body["role"] == "admin"
    assert body["email"] == world.admin_with_driver_email
    assert body["driver_id"] == str(world.admin_driver_id)
    probe.assert_no_effects()
    # Los roles permitidos SI llegan a consultar Driver (control del orden de la comprobacion del rol).
    assert "drivers" in probe.queried_tables


def test_me_driver_with_a_driver_record_keeps_its_response_and_driver_id(client, world, probe):
    response = client.get("/api/auth/me", headers=world.own_headers)

    assert response.status_code == 200
    assert response.json() == {
        "id": str(world.own_user_id),
        "email": world.own_email,
        "role": "driver",
        "driver_id": str(world.own_driver_id),
    }
    probe.assert_no_effects()
    assert "drivers" in probe.queried_tables


def test_me_driver_without_a_driver_record_is_still_200_with_driver_id_null(client, world, probe):
    """Un driver sin Driver asociado esta permitido en /auth/me (matriz de la seccion 10.2): no es un 403."""
    response = client.get("/api/auth/me", headers=world.nodriver_headers)

    assert response.status_code == 200
    assert response.json() == {
        "id": str(world.nodriver_id),
        "email": world.nodriver_email,
        "role": "driver",
        "driver_id": None,
    }
    assert "driver_id" in response.json()  # la clave siempre esta presente
    probe.assert_no_effects()


def test_me_missing_credentials_is_401(client, world, probe):
    response = client.get("/api/auth/me")

    assert response.status_code == 401
    probe.assert_no_effects()
    assert "drivers" not in probe.queried_tables


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_me_invalid_jwt_is_401(client, world, probe, name):
    response = client.get("/api/auth/me", headers=_invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_no_effects()
    assert "drivers" not in probe.queried_tables


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_me_api_key_alone_is_401(client, monkeypatch, world, probe, configured_key, sent_key):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = client.get("/api/auth/me", headers={"X-N8N-API-Key": sent_key})

    assert response.status_code == 401
    probe.assert_no_effects()
    assert "drivers" not in probe.queried_tables


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_me_api_key_plus_jwt_is_evaluated_by_the_jwt_alone(client, monkeypatch, world, api_key_header):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    admin = client.get("/api/auth/me", headers={**world.admin_headers, **api_key_header})
    driver = client.get("/api/auth/me", headers={**world.own_headers, **api_key_header})
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")
    unknown = client.get("/api/auth/me", headers=api_key_header)

    assert admin.status_code == 200 and admin.json()["role"] == "admin"
    assert driver.status_code == 200 and driver.json()["driver_id"] == str(world.own_driver_id)
    # La API key valida no rescata a un rol desconocido: el resultado es el del JWT.
    assert unknown.status_code == 403


# --------------------------------------------------------------------------------- 2. GET /api/drivers/{id}/shipments


@pytest.mark.parametrize("target", ["existing", "missing"])
@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=_role_id)
def test_route_unknown_role_is_403_without_reading_drivers_or_shipments(client, world, probe, role, target):
    driver_id = world.own_driver_id if target == "existing" else world.ghost_id
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = client.get(_route_url(driver_id))

    assert response.status_code == 403
    assert list(response.json()) == ["detail"]
    probe.assert_no_effects()
    # 403 inmediato: ni `drivers` (existencia) ni `shipments` (ruta) ni ninguna otra tabla.
    assert not {"drivers", "shipments"} & probe.queried_tables
    assert probe.queried_tables == set()
    for leaked in world.leaks:
        assert leaked not in response.text, leaked


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=_role_id)
def test_route_unknown_role_gets_the_same_403_for_an_existing_and_a_missing_driver(client, world, role):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    existing = client.get(_route_url(world.own_driver_id))
    missing = client.get(_route_url(world.ghost_id))

    assert existing.status_code == 403
    assert _signature(existing) == _signature(missing)


def test_route_403_is_identical_for_every_unknown_role_and_for_the_driver_403(client, world):
    """Quien recibe el 403 no puede distinguir por que: ni el rol, ni el Driver pedido, ni la propiedad."""
    signatures = []
    for role in UNKNOWN_ROLES:
        app.dependency_overrides[get_current_user] = lambda role=role: _stub_user(role)
        signatures.append(_signature(client.get(_route_url(world.own_driver_id))))
        signatures.append(_signature(client.get(_route_url(world.ghost_id))))
    app.dependency_overrides.pop(get_current_user)  # vuelve la autenticacion real del JWT
    driver_403 = client.get(_route_url(world.other_driver_id), headers=world.own_headers)

    assert driver_403.status_code == 403
    assert all(signature == signatures[0] for signature in signatures)
    assert signatures[0] == _signature(driver_403)


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=_role_id)
def test_route_unknown_role_with_a_driver_record_does_not_inherit_ownership(client, world, probe, role):
    """Un rol desconocido que es el dueno del Driver pedido tampoco recibe su ruta: solo `driver` hereda propiedad."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.own_user_id)

    response = client.get(_route_url(world.own_driver_id))

    assert response.status_code == 403
    probe.assert_no_effects()
    assert probe.queried_tables == set()
    for leaked in world.leaks:
        assert leaked not in response.text, leaked


def test_route_admin_gets_200_for_any_existing_driver_and_404_for_a_missing_one(client, world, probe):
    own = client.get(_route_url(world.own_driver_id), headers=world.admin_headers)
    other = client.get(_route_url(world.other_driver_id), headers=world.admin_headers)
    missing = client.get(_route_url(world.ghost_id), headers=world.admin_headers)

    assert own.status_code == 200
    assert [item["id"] for item in own.json()] == world.expected_route
    assert other.status_code == 200
    assert len(other.json()) == 1
    assert missing.status_code == 404
    # Solo lecturas; la existencia y la ruta si se consultan para un admin (control del orden de la comprobacion).
    assert {"drivers", "shipments"} <= probe.queried_tables
    probe.assert_no_effects()


def test_route_driver_gets_200_with_its_own_route_only(client, world, probe):
    response = client.get(_route_url(world.own_driver_id), headers=world.own_headers)

    assert response.status_code == 200
    body = response.json()
    # Orden assigned_at ASC; solo activos y los terminales del dia operativo; nunca el envio de otro conductor.
    assert [item["id"] for item in body] == world.expected_route
    assert all(set(item) == ROUTE_KEYS for item in body)
    assert [item["status"] for item in body] == ["delivered", "assigned", "in_transit"]
    for excluded in world.excluded_from_route:
        assert excluded not in response.text
    probe.assert_no_effects()


@pytest.mark.parametrize("target", ["other_driver", "missing_driver"])
def test_route_driver_is_403_for_an_other_or_a_missing_driver(client, world, probe, target):
    driver_id = world.other_driver_id if target == "other_driver" else world.ghost_id

    response = client.get(_route_url(driver_id), headers=world.own_headers)

    assert response.status_code == 403
    probe.assert_no_effects()
    assert "shipments" not in probe.queried_tables
    for leaked in world.leaks:
        assert leaked not in response.text, leaked


@pytest.mark.parametrize("target", ["existing", "missing"])
def test_route_driver_without_a_driver_record_is_403(client, world, probe, target):
    driver_id = world.own_driver_id if target == "existing" else world.ghost_id

    response = client.get(_route_url(driver_id), headers=world.nodriver_headers)

    assert response.status_code == 403
    probe.assert_no_effects()
    assert "shipments" not in probe.queried_tables


def test_route_driver_403_is_the_same_for_an_other_a_missing_and_no_driver_record(client, world):
    other = client.get(_route_url(world.other_driver_id), headers=world.own_headers)
    missing = client.get(_route_url(world.ghost_id), headers=world.own_headers)
    no_record = client.get(_route_url(world.own_driver_id), headers=world.nodriver_headers)

    assert other.status_code == 403
    assert _signature(other) == _signature(missing) == _signature(no_record)
    # El texto que ya recibia un driver no cambia.
    assert other.json() == {"detail": DRIVER_ROUTE_FORBIDDEN_DETAIL}


@pytest.mark.parametrize("target", ["existing", "missing"])
def test_route_missing_credentials_is_401(client, world, probe, target):
    driver_id = world.own_driver_id if target == "existing" else world.ghost_id

    response = client.get(_route_url(driver_id))

    assert response.status_code == 401
    probe.assert_no_effects()
    assert not {"drivers", "shipments"} & probe.queried_tables


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_route_invalid_jwt_is_401(client, world, probe, name):
    response = client.get(_route_url(world.own_driver_id), headers=_invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_no_effects()
    assert not {"drivers", "shipments"} & probe.queried_tables


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_route_api_key_alone_is_401(client, monkeypatch, world, probe, configured_key, sent_key):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = client.get(_route_url(world.own_driver_id), headers={"X-N8N-API-Key": sent_key})

    assert response.status_code == 401
    probe.assert_no_effects()
    assert not {"drivers", "shipments"} & probe.queried_tables


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_route_api_key_plus_jwt_is_evaluated_by_the_jwt_alone(client, monkeypatch, world, api_key_header):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    admin = client.get(_route_url(world.own_driver_id), headers={**world.admin_headers, **api_key_header})
    own = client.get(_route_url(world.own_driver_id), headers={**world.own_headers, **api_key_header})
    other = client.get(_route_url(world.other_driver_id), headers={**world.own_headers, **api_key_header})
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")
    unknown = client.get(_route_url(world.own_driver_id), headers=api_key_header)

    assert admin.status_code == 200
    assert own.status_code == 200
    # La API key valida no rescata a un driver ajeno ni a un rol desconocido: el resultado es el del JWT.
    assert other.status_code == 403
    assert unknown.status_code == 403


# --------------------------------------------------------------------------------- 3. recorrido transversal (seccion 14)

# Las 14 operaciones protegidas IMPLEMENTADAS de la matriz de la seccion 10.2 (sin POST /api/auth/login, que es
# publica, ni GET /api/reports/daily, que no esta implementada). `kind`: "human" (get_current_user) o "identity"
# (rutas dobles y de servicio, que llaman a authenticate_jwt_user). `entity`: el recurso del {id}, si lo hay.
ORDER_BODY = {
    "customer_name": "Empresa XYZ",
    "origin_address": "Calle 1 # 2-3",
    "destination_address": "Carrera 4 # 5-6",
    "priority": "normal",
}
SWEEP = [
    ("GET /api/auth/me", "GET", "/api/auth/me", None, "human", None),
    ("GET /api/orders", "GET", "/api/orders", None, "human", None),
    ("POST /api/orders", "POST", "/api/orders", ORDER_BODY, "human", None),
    ("GET /api/orders/{id}", "GET", "/api/orders/{id}", None, "human", "order"),
    ("PATCH /api/orders/{id}/status", "PATCH", "/api/orders/{id}/status", {"status": "cancelled"}, "human", "order"),
    ("GET /api/shipments", "GET", "/api/shipments", None, "identity", None),
    ("GET /api/shipments/{id}", "GET", "/api/shipments/{id}", None, "human", "shipment"),
    ("POST /api/shipments/{id}/assign", "POST", "/api/shipments/{id}/assign", None, "identity", "shipment"),
    (
        "PATCH /api/shipments/{id}/status",
        "PATCH",
        "/api/shipments/{id}/status",
        {"status": "in_transit"},
        "human",
        "shipment",
    ),
    (
        "PATCH /api/shipments/{id}/risk",
        "PATCH",
        "/api/shipments/{id}/risk",
        {"delay_risk_score": 0.5},
        "identity",
        "shipment",
    ),
    ("GET /api/vehicles", "GET", "/api/vehicles", None, "human", None),
    (
        "PATCH /api/vehicles/{id}/status",
        "PATCH",
        "/api/vehicles/{id}/status",
        {"status": "maintenance"},
        "human",
        "vehicle",
    ),
    ("GET /api/drivers", "GET", "/api/drivers", None, "human", None),
    ("GET /api/drivers/{id}/shipments", "GET", "/api/drivers/{id}/shipments", None, "human", "driver"),
]

# (operacion, recurso): "existing", "missing" o None cuando la ruta no tiene {id}.
SWEEP_REQUESTS = [
    pytest.param(case, target, id=f"{case[0]} [{target or 'sin id'}]")
    for case in SWEEP
    for target in (["existing", "missing"] if case[5] else [None])
]
ID_ROUTES = [pytest.param(case, id=case[0]) for case in SWEEP if case[5]]


def _simulate_authenticated_user(monkeypatch, kind, role, user_id=None):
    """Autentica a un usuario simulado con ese rol y devuelve las cabeceras que la peticion necesita."""
    user = _stub_user(role, user_id)
    if kind == "human":
        app.dependency_overrides[get_current_user] = lambda: user
        return {}
    # Rutas dobles y de servicio: authenticate_jwt_user es una llamada directa (no un Depends), no se puede
    # reemplazar con dependency_overrides. Se sustituye en app.deps, que es donde la dependencia la resuelve.
    monkeypatch.setattr(deps_module, "authenticate_jwt_user", lambda token, db: user)
    return {"Authorization": "Bearer jwt-simulado"}


def _sweep_request(client, world, case, target, headers):
    _, method, path, body, _, entity = case
    if entity:
        resource_id = world.entity_ids[entity] if target == "existing" else world.ghost_id
        path = path.replace("{id}", str(resource_id))
    kwargs = {"headers": headers}
    if body is not None:
        kwargs["json"] = body
    return client.request(method, path, **kwargs)


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=_role_id)
@pytest.mark.parametrize("case,target", SWEEP_REQUESTS)
def test_unknown_role_is_403_on_every_protected_route_without_effects(
    client, monkeypatch, world, probe, case, target, role
):
    headers = _simulate_authenticated_user(monkeypatch, case[4], role)

    response = _sweep_request(client, world, case, target, headers)

    assert response.status_code == 403, (case[0], target, response.text)
    assert list(response.json()) == ["detail"]
    # No modifica datos ni publica eventos: filas intactas, sin commit ni rollback, sin escrituras, sin evento
    # Redis, sin aviso a n8n, sin tarea en segundo plano, sin punto de serializacion FIFO, sin estado terminal.
    probe.assert_no_effects()
    # Y la autorizacion va antes que cualquier consulta: no se lee ninguna tabla (tampoco `users`: el usuario
    # simulado reemplaza la autenticacion del JWT).
    assert probe.queried_tables == set()
    for leaked in world.leaks:
        assert leaked not in response.text, leaked


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=_role_id)
@pytest.mark.parametrize("case", ID_ROUTES)
def test_unknown_role_403_is_identical_for_an_existing_and_a_missing_resource(client, monkeypatch, world, case, role):
    headers = _simulate_authenticated_user(monkeypatch, case[4], role)

    existing = _sweep_request(client, world, case, "existing", headers)
    missing = _sweep_request(client, world, case, "missing", headers)

    assert existing.status_code == 403
    assert _signature(existing) == _signature(missing)


def test_sweep_control_the_same_simulation_with_the_admin_role_is_authenticated(client, monkeypatch, world):
    """Control positivo: el mecanismo del recorrido autentica de verdad; el 403 se debe al rol y no al stub.

    Con rol admin, una ruta humana y una ruta doble (los dos mecanismos de simulacion) responden 200, y con el
    rol admin la ruta de servicio sigue siendo 403 (matriz: admin `No` en PATCH /api/shipments/{id}/risk).
    """
    human = _simulate_authenticated_user(monkeypatch, "human", UserRole.admin)
    assert client.get("/api/vehicles", headers=human).status_code == 200
    assert client.get("/api/auth/me", headers=human).status_code == 200

    identity = _simulate_authenticated_user(monkeypatch, "identity", UserRole.admin)
    assert client.get("/api/shipments", headers=identity).status_code == 200
    risk = client.patch(
        f"/api/shipments/{world.entity_ids['shipment']}/risk", json={"delay_risk_score": 0.5}, headers=identity
    )
    assert risk.status_code == 403


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_sweep_covers_every_implemented_matrix_operation_and_not_the_unimplemented_one(client):
    """GET /api/reports/daily no esta implementada (spec seccion 10.2): si se registra, esta prueba falla para que
    se anada al recorrido (con su politica ya escrita en la seccion 7 y en la matriz) y no quede sin cubrir."""
    paths = client.get("/openapi.json").json()["paths"]
    registered = {(method.upper(), re.sub(r"\{[^}]+\}", "{id}", path)) for path, ops in paths.items() for method in ops}

    assert "/api/reports/daily" not in paths
    for _, method, path, _, _, _ in SWEEP:
        assert (method, path) in registered, (method, path)
