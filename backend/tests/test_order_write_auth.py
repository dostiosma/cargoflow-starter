"""Bloque 2E-4: POST /api/orders y PATCH /api/orders/{id}/status solo para admin (spec secciones 6, 7, 10.2, 10.4 y 14).

Rutas HUMANAS (seccion 10.4): usan require_admin_identity, que reutiliza get_current_user. La API key de
servicio se ignora siempre y la identidad de servicio no tiene permiso (no hay ninguna operacion de servicio
nueva). Matriz que fijan estas pruebas, para cada una de las dos operaciones:

- admin: comportamiento ya definido (POST 201 con su Shipment; PATCH, el orden de resolucion de la seccion 7).
- driver, con y sin Driver asociado: 403. En PATCH, un pedido existente (con o sin Shipment, con recursos
  ocupados) y uno inexistente dan el MISMO 403: el rol se comprueba antes de consultar el recurso y el 404 solo
  lo ve un admin.
- rol que no es admin ni driver: 403 (lista de permitidos), sin heredar permisos.
- credencial ausente o invalida: 401; API key sola: 401; JWT + API key: se evalua solo el JWT.
- un 403 no tiene efectos (seccion 7): ninguna fila cambia, no hay commit ni rollback explicito, no se invoca nada
  de la logica de negocio (ni el punto FIFO, ni created_at, ni la programacion del aviso a n8n, ni
  apply_terminal_state, ni la publicacion del evento), no se ejecuta ninguna sentencia de escritura ni se toma
  ningun lock, y la unica tabla consultada es `users` (la lectura del JWT, permitida).

Las pruebas de autorizacion usan SIEMPRE un cuerpo valido (POST) o un `status` valido (PATCH): no fijan el orden
de 422 respecto de 401 o 403 (seccion 10.4). Los 422 se prueban solo con identidad de admin.

Ademas se protegen las reglas de negocio del camino de admin, ya existentes y sin cambios: en POST, el punto FIFO
antes de cualquier insercion, created_at despues del punto, Order y Shipment en una transaccion con un unico
commit y el aviso a n8n solo tras commit y refresh, sin que sus fallos alteren el 201; en PATCH, el orden de
resolucion (404, 409, 400, 400, 500, 200), el orden de locks Shipment -> Order, la liberacion exclusiva por
apply_terminal_state, el unico evento tras el commit, y que la cancelacion no toma el punto FIFO.

Los escenarios son coherentes con la seccion 6: un Shipment activo (assigned o in_transit) tiene vehiculo
`in_use`, conductor `busy`, assigned_at y estimated_delivery = assigned_at + 4 h; uno terminal tiene recursos
`available`; uno pending no tiene ningun dato de asignacion (salvo el escenario de inconsistencia del caso 6); y
Order.status refleja el del Shipment.
"""

import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx2
import jwt
import pytest
from fastapi import BackgroundTasks
from fastapi.routing import APIRoute
from sqlalchemy import event, inspect
from sqlalchemy.dialects import postgresql

import app.n8n_client as n8n_client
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
WEBHOOK_URL = "http://n8n:5678/webhook"
WEBHOOK_SECRET = "secreto-de-prueba-no-real-7f3a"
BASE = datetime(2026, 12, 7, 8, 0, 0)

ORDER_PAYLOAD = {
    "customer_name": "Empresa XYZ",
    "origin_address": "Bogota",
    "destination_address": "Chia",
    "priority": "high",
}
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

# Eventos que registra el Probe, en orden. Un 401 o 403 no debe producir NINGUNO.
POINT = "acquire_queue_point"
CREATED_AT = "next_order_created_at"
NOTIFY = "notify_order_created"
TERMINAL = "apply_terminal_state"
PUBLISH = "publish_shipment_status_changed"


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_courier(db_session, tag, status):
    """Pedido con Shipment en `status` asignado a su propio conductor y vehiculo, coherente con la seccion 6.

    assigned / in_transit: vehiculo `in_use` y conductor `busy`. delivered / cancelled: recursos ya liberados
    (`available`), con actual_delivery. Devuelve (user, driver, vehicle, order, shipment).
    """
    assert status in (OrderStatus.assigned, OrderStatus.in_transit, OrderStatus.delivered, OrderStatus.cancelled)
    active = status in (OrderStatus.assigned, OrderStatus.in_transit)
    user = _make_user(db_session, f"{tag}@example.com", UserRole.driver)
    vehicle = Vehicle(
        plate=tag[:6].upper(),
        type=VehicleType.van,
        capacity_kg=1000,
        status=VehicleStatus.in_use if active else VehicleStatus.available,
    )
    db_session.add(vehicle)
    db_session.commit()
    db_session.refresh(vehicle)
    driver = Driver(
        user_id=user.id,
        name=f"Conductor {tag}",
        vehicle_id=None,
        status=DriverStatus.busy if active else DriverStatus.available,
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
    shipment = Shipment(
        order_id=order.id,
        vehicle_id=vehicle.id,
        driver_id=driver.id,
        assigned_at=BASE,
        estimated_delivery=BASE + timedelta(hours=4),
        actual_delivery=BASE + timedelta(hours=2) if not active else None,
        status=status,
        delay_risk_score=0.9 if status == OrderStatus.in_transit else None,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return SimpleNamespace(user=user, driver=driver, vehicle=vehicle, order=order, shipment=shipment)


def _make_pending(db_session, tag, with_shipment=True):
    """Pedido `pending` con su Shipment `pending` y los cuatro campos de asignacion nulos (o sin Shipment)."""
    order = Order(
        customer_name=f"Cliente {tag}",
        origin_address=f"Origen {tag}",
        destination_address=f"Destino {tag}",
        priority=OrderPriority.normal,
        status=OrderStatus.pending,
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)
    shipment = None
    if with_shipment:
        shipment = Shipment(order_id=order.id, status=OrderStatus.pending)
        db_session.add(shipment)
        db_session.commit()
        db_session.refresh(shipment)
    return SimpleNamespace(order=order, shipment=shipment)


def _bearer(user, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user.id))
    return {"Authorization": f"{scheme} {token}"}


def _post(client, headers=None, payload=None):
    return client.post("/api/orders", json=ORDER_PAYLOAD if payload is None else payload, headers=headers or {})


def _cancel(client, order_id, headers=None, requested="cancelled"):
    return client.patch(f"/api/orders/{order_id}/status", json={"status": requested}, headers=headers or {})


def _signature(response):
    """Todo lo que un cliente puede observar de una respuesta: codigo, cuerpo y cabeceras."""
    return response.status_code, response.json(), dict(response.headers)


def _stub_user(role, user_id=None):
    return SimpleNamespace(id=user_id or uuid.uuid4(), role=role)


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


def _changes(before, after):
    """{(tabla, id): {columnas que cambiaron}} entre dos snapshots; vacio si no cambio nada."""
    assert before.keys() == after.keys(), "se crearon o eliminaron filas"
    return {
        key: {col for col in before[key] if before[key][col] != after[key][col]}
        for key in before
        if before[key] != after[key]
    }


class Probe:
    """Observa una peticion: filas, eventos de la logica de negocio, commit/rollback, SQL y locks.

    `events` es el orden de lo que ocurre dentro de la operacion: el punto FIFO, created_at, commit, rollback,
    refresh, la programacion y ejecucion del aviso, apply_terminal_state y la publicacion del evento. Un 401 o un
    403 deja `events` vacio.
    """

    def __init__(self, db_session, events, calls, sql, locks, recording):
        self._db = db_session
        self.events = events
        self.calls = calls
        self._sql = sql
        self._locks = locks
        self._recording = recording
        self.rebase()

    def snapshot(self):
        """Instantanea de las filas SIN registrar sus lecturas como actividad de la peticion."""
        self._recording[0] = False
        try:
            return _snapshot(self._db)
        finally:
            self._recording[0] = True

    def rebase(self):
        """Fija el estado actual como linea base (tras crear mas datos dentro de una prueba)."""
        self.before = self.snapshot()
        self.events.clear()
        self.calls.clear()
        self._sql.clear()
        self._locks.clear()

    @property
    def statements(self):
        return [s for s in self._sql if not s.startswith("<<")]

    @property
    def sql_tables(self):
        """Tablas sobre las que se emitio alguna sentencia SQL durante la peticion."""
        tables = set()
        for statement in self.statements:
            tables.update(re.findall(r"(?:FROM|JOIN|INTO|UPDATE)\s+(\w+)", statement, flags=re.IGNORECASE))
        return tables

    @property
    def locked_tables(self):
        """Tablas de cada SELECT ... FOR UPDATE (compilado para PostgreSQL), en el orden en que se tomaron."""
        return [set(re.findall(r"FROM (\w+)", sql)) for sql in self._locks]

    def statements_before_the_point(self):
        assert "<<ACQUIRE>>" in self._sql, "la operacion no adquirio el punto de serializacion"
        return [s.lower() for s in self._sql[: self._sql.index("<<ACQUIRE>>")]]

    def changes(self):
        return _changes(self.before, self.snapshot())

    def assert_nothing_changed(self):
        # Cambios pendientes en la sesion (autoflush esta desactivado en las pruebas) serian una
        # modificacion hecha antes de rechazar la peticion: expire_all() los descartaria sin verlos.
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.changes() == {}

    def assert_rejected_before_the_business_logic(self):
        """Un 401 o un 403: la operacion de negocio no llega a ejecutarse ni deja rastro."""
        self.assert_nothing_changed()
        assert self.events == []  # ni punto FIFO, ni created_at, ni commit/rollback/refresh, ni aviso, ni estado terminal
        assert self.locked_tables == []
        # Ninguna sentencia de escritura y la unica tabla leida es `users` (la lectura del JWT).
        assert all(s.lstrip().lower().startswith("select") for s in self.statements)
        assert self.sql_tables <= {"users"}


@pytest.fixture()
def world(db_session):
    """Un admin; un driver con Driver y un pedido asignado propio; otro conductor con un pedido en transito; un
    pedido pending; un pedido sin Shipment; un driver sin Driver. `ghost` es un UUID sin pedido.

    Nunca hay mas de un Shipment activo por conductor, y los recursos de los envios activos estan ocupados.
    """
    admin = _make_user(db_session, "admin-escritura@example.com", UserRole.admin)
    nodriver = _make_user(db_session, "sin-driver-escritura@example.com", UserRole.driver)
    assigned = _make_courier(db_session, "asignado", OrderStatus.assigned)
    in_transit = _make_courier(db_session, "transito", OrderStatus.in_transit)
    pending = _make_pending(db_session, "pendiente")
    no_shipment = _make_pending(db_session, "sinenvio", with_shipment=False)
    return SimpleNamespace(
        admin=admin,
        nodriver=nodriver,
        driver=assigned.user,
        assigned=assigned,
        in_transit=in_transit,
        pending=pending,
        no_shipment=no_shipment,
        orders=[assigned.order, in_transit.order, pending.order, no_shipment.order],
        ghost=uuid.uuid4(),
    )


@pytest.fixture()
def probe(db_session, world, monkeypatch):
    events, calls, sql, locks = [], defaultdict(list), [], []
    recording = [True]

    def record(name, *args):
        events.append(name)
        calls[name].append(args)

    # Funciones de negocio del router: se envuelven (el punto FIFO, created_at y el estado terminal siguen
    # siendo los reales) o se sustituyen (el aviso a n8n y el evento, que no deben tocar red ni Redis).
    real_point, real_created_at, real_terminal = (
        orders_module.acquire_queue_point,
        orders_module.next_order_created_at,
        orders_module.apply_terminal_state,
    )

    def point(db):
        if recording[0]:
            sql.append("<<ACQUIRE>>")
        record(POINT)
        return real_point(db)

    def created_at(db):
        record(CREATED_AT)
        return real_created_at(db)

    def terminal(shipment, new_status, db):
        record(TERMINAL, shipment.id, new_status)
        return real_terminal(shipment, new_status, db)

    monkeypatch.setattr(orders_module, "acquire_queue_point", point)
    monkeypatch.setattr(orders_module, "next_order_created_at", created_at)
    monkeypatch.setattr(orders_module, "apply_terminal_state", terminal)
    monkeypatch.setattr(orders_module, "notify_order_created", lambda order_id, shipment_id: record(NOTIFY, order_id, shipment_id))
    monkeypatch.setattr(orders_module, "publish_shipment_status_changed", lambda shipment_id, new_status: record(PUBLISH, shipment_id, new_status))

    original_add_task = BackgroundTasks.add_task

    def add_task(self, func, *args, **kwargs):
        record("add_task", *args)
        return original_add_task(self, func, *args, **kwargs)

    monkeypatch.setattr(BackgroundTasks, "add_task", add_task)

    for name in ("commit", "rollback", "refresh"):

        def spy(*args, _original=getattr(db_session, name), _name=name, **kwargs):
            record(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(db_session, name, spy)

    bind = db_session.get_bind()

    def before_cursor(conn, cursor, statement, parameters, context, executemany):
        if recording[0]:
            sql.append(statement)

    def record_lock(orm_execute_state):
        if recording[0] and orm_execute_state.is_select:
            compiled = str(orm_execute_state.statement.compile(dialect=postgresql.dialect()))
            if "FOR UPDATE" in compiled:
                locks.append(compiled)

    event.listen(bind, "before_cursor_execute", before_cursor)
    event.listen(db_session, "do_orm_execute", record_lock)
    try:
        yield Probe(db_session, events, calls, sql, locks, recording)
    finally:
        event.remove(bind, "before_cursor_execute", before_cursor)
        event.remove(db_session, "do_orm_execute", record_lock)


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


# Los cinco pedidos con los que se prueba el PATCH: cuatro existentes (de estados distintos; uno con su vehiculo
# `in_use` y su conductor `busy` y otro sin Shipment) y uno inexistente.
ORDERS = ["pending", "assigned_own", "in_transit_other", "no_shipment", "ghost"]


def _order_id(world, name):
    return {
        "pending": world.pending.order.id,
        "assigned_own": world.assigned.order.id,
        "in_transit_other": world.in_transit.order.id,
        "no_shipment": world.no_shipment.order.id,
        "ghost": world.ghost,
    }[name]


def _persisted(db_session, model, row_id):
    """Fila releida de la base. Sus consultas se registran como SQL: usarla DESPUES de las aserciones del Probe."""
    db_session.expire_all()
    return db_session.query(model).filter(model.id == row_id).one()


def _assert_active_resources_untouched(db_session, world):
    """Los recursos de los dos envios activos siguen ocupados: un rechazo no libera nada."""
    for courier in (world.assigned, world.in_transit):
        assert _persisted(db_session, Vehicle, courier.vehicle.id).status == VehicleStatus.in_use
        assert _persisted(db_session, Driver, courier.driver.id).status == DriverStatus.busy
        assert _persisted(db_session, Shipment, courier.shipment.id).actual_delivery is None


# =============================================================================================
# POST /api/orders
# =============================================================================================

# --------------------------------------------------------------------------------- 1. admin


def test_post_admin_creates_the_order_and_its_shipment_201(client, db_session, world, probe):
    response = _post(client, _bearer(world.admin))

    assert response.status_code == 201
    body = response.json()
    assert set(body) == ORDER_OUT_KEYS
    assert body["customer_name"] == ORDER_PAYLOAD["customer_name"]
    assert body["priority"] == "high"
    assert body["status"] == "pending"

    # Se crea exactamente un Order y un Shipment `pending` sin datos de asignacion, y nada mas cambia.
    after = probe.snapshot()
    created = after.keys() - probe.before.keys()
    assert sorted(table for table, _ in created) == ["orders", "shipments"]
    assert all(after[key] == probe.before[key] for key in probe.before)
    order_id = uuid.UUID(body["id"])
    shipment = _persisted(db_session, Shipment, next(row_id for table, row_id in created if table == "shipments"))
    assert shipment.order_id == order_id
    assert shipment.status == OrderStatus.pending
    assert (shipment.vehicle_id, shipment.driver_id, shipment.assigned_at, shipment.estimated_delivery) == (None,) * 4
    assert _persisted(db_session, Order, order_id).created_at is not None

    # Orden transaccional ya definido: el punto FIFO primero, created_at despues; un unico commit; el aviso a
    # n8n solo se programa tras el commit y el refresh, con los ids creados.
    assert probe.events == [POINT, CREATED_AT, "commit", "refresh", "add_task", NOTIFY]
    assert probe.calls[NOTIFY] == [(order_id, shipment.id)]
    assert probe.calls["add_task"] == [(order_id, shipment.id)]


def test_post_admin_takes_the_fifo_point_before_touching_orders_or_shipments(client, world, probe):
    assert _post(client, _bearer(world.admin)).status_code == 201

    # Lo unico que se ejecuta antes del punto FIFO es la lectura de `users` del JWT.
    for statement in probe.statements_before_the_point():
        assert not re.search(r"\b(shipments|orders)\b", statement), statement
    assert probe.calls[POINT] == [()]
    assert probe.calls[CREATED_AT] == [()]


NOTIFICATION_FAILURES = [
    pytest.param({"error": httpx2.ConnectError("conexion rechazada")}, id="error-de-conexion"),
    pytest.param({"error": httpx2.ReadTimeout("lectura agotada")}, id="timeout"),
    pytest.param({"response": httpx2.Response(500)}, id="http-500"),
]


@pytest.mark.parametrize("failure", NOTIFICATION_FAILURES)
def test_post_admin_notification_failure_does_not_alter_the_201_or_the_committed_order(
    client, db_session, world, probe, monkeypatch, failure
):
    # Con la funcion real de aviso: su fallo no cambia el 201 ni el pedido ya confirmado.
    monkeypatch.setattr(orders_module, "notify_order_created", n8n_client.notify_order_created)
    monkeypatch.setattr(settings, "n8n_webhook_url", WEBHOOK_URL)
    monkeypatch.setattr(settings, "n8n_webhook_secret", WEBHOOK_SECRET)
    attempts = []

    def fake_post(url, **kwargs):
        attempts.append(url)
        if "error" in failure:
            raise failure["error"]
        return failure["response"]

    monkeypatch.setattr(n8n_client.httpx2, "post", fake_post)

    response = _post(client, _bearer(world.admin))

    assert response.status_code == 201
    assert len(attempts) == 1
    assert _persisted(db_session, Order, uuid.UUID(response.json()["id"])).status == OrderStatus.pending
    assert probe.events == [POINT, CREATED_AT, "commit", "refresh", "add_task"]


def test_post_admin_invalid_body_is_422_without_effects(client, world, probe):
    # Solo con identidad autorizada: el orden de 422 respecto de 401 y 403 no forma parte del contrato.
    for payload in ({}, {"customer_name": "solo el nombre"}, {**ORDER_PAYLOAD, "priority": "urgentisima"}):
        assert _post(client, _bearer(world.admin), payload).status_code == 422
    probe.assert_nothing_changed()
    assert probe.events == []


# --------------------------------------------------------------------------------- 2. driver


@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_post_driver_is_403_without_effects(client, world, probe, who):
    user = world.driver if who == "driver_with_record" else world.nodriver

    response = _post(client, _bearer(user))

    assert response.status_code == 403
    probe.assert_rejected_before_the_business_logic()
    assert probe.calls[POINT] == [] and probe.calls[CREATED_AT] == []
    assert probe.calls["add_task"] == [] and probe.calls[NOTIFY] == []


def test_post_driver_403_is_identical_with_and_without_driver_record(client, world):
    with_record = _post(client, _bearer(world.driver))
    without_record = _post(client, _bearer(world.nodriver))

    assert with_record.status_code == 403
    assert _signature(with_record) == _signature(without_record)
    assert list(with_record.json()) == ["detail"]


# --------------------------------------------------------------------------------- 3. rol desconocido


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=lambda r: repr(r))
def test_post_unknown_role_is_403_without_effects(client, world, probe, role):
    """Lista de permitidos: un usuario autenticado que no es admin ni driver no crea pedidos."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = _post(client)

    assert response.status_code == 403
    probe.assert_rejected_before_the_business_logic()
    # El stub reemplaza a get_current_user, asi que no se lee ni `users`: no se ejecuta ninguna sentencia.
    assert probe.statements == []


@pytest.mark.parametrize("role", ["auditor", None], ids=lambda r: repr(r))
def test_post_unknown_role_does_not_inherit_driver_permissions_even_with_a_driver_record(client, world, probe, role):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.driver.id)

    assert _post(client).status_code == 403
    probe.assert_rejected_before_the_business_logic()


def test_post_unknown_role_403_is_identical_to_the_driver_403(client, world):
    driver_403 = _post(client, _bearer(world.driver))
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")

    assert driver_403.status_code == 403
    assert _signature(_post(client)) == _signature(driver_403)


# --------------------------------------------------------------------------------- 4. credenciales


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


def test_post_missing_credentials_is_401_without_effects(client, world, probe):
    response = _post(client)

    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_post_invalid_jwt_is_401_without_effects(client, world, probe, name):
    response = _post(client, _invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


# --------------------------------------------------------------------------------- 5. API key (ruta humana)


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_post_api_key_alone_is_401_never_201_403_or_503(client, monkeypatch, world, probe, configured_key, sent_key):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _post(client, {"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana, seccion 10.4). La identidad de servicio no crea pedidos.
    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


API_KEY_HEADERS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
API_KEY_IDS = ["valid_key", "wrong_key", "empty_key"]


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_post_jwt_admin_plus_api_key_is_evaluated_by_the_jwt_alone(client, db_session, world, probe, service_key, api_key_header):
    response = _post(client, {**_bearer(world.admin), **api_key_header})

    # Sin ambiguedad: JWT + API key no es un 401; se evalua el JWT y el admin crea el pedido de forma normal.
    assert response.status_code == 201
    assert probe.events == [POINT, CREATED_AT, "commit", "refresh", "add_task", NOTIFY]
    assert _persisted(db_session, Order, uuid.UUID(response.json()["id"])).status == OrderStatus.pending


@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_post_jwt_driver_plus_api_key_is_403_never_access(client, world, probe, service_key, api_key_header, who):
    user = world.driver if who == "driver_with_record" else world.nodriver

    response = _post(client, {**_bearer(user), **api_key_header})

    # La API key valida no rescata a un driver ni cambia el resultado del JWT.
    assert response.status_code == 403
    probe.assert_rejected_before_the_business_logic()


def test_post_jwt_driver_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key):
    plain = _post(client, _bearer(world.driver))
    with_key = _post(client, {**_bearer(world.driver), **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_post_invalid_jwt_plus_valid_api_key_is_401(client, world, probe, service_key, name):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    response = _post(client, {**_invalid_credentials(world)[name], **service_key})

    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_post_openapi_does_not_declare_the_service_api_key(client):
    """La ruta humana no acepta X-N8N-API-Key: no figura entre sus parametros ni su seguridad en OpenAPI."""
    operation = client.get("/openapi.json").json()["paths"]["/api/orders"]["post"]

    names = {parameter["name"].lower() for parameter in operation.get("parameters", [])}
    assert "x-n8n-api-key" not in names
    # Su seguridad declarada es el bearer de los JWT humanos y nada mas.
    assert list(operation.get("security", [{}])[0]) == ["OAuth2PasswordBearer"]


# =============================================================================================
# PATCH /api/orders/{id}/status
# =============================================================================================

# --------------------------------------------------------------------------------- 6. admin (negocio sin cambios)


def test_patch_admin_cancels_a_pending_order_and_keeps_every_other_row(client, db_session, world, probe):
    order, shipment = world.pending.order, world.pending.shipment

    response = _cancel(client, order.id, _bearer(world.admin))

    assert response.status_code == 200
    assert response.json()["id"] == str(order.id)
    assert response.json()["status"] == "cancelled"
    # Cambian el Shipment (estado y fecha de cierre) y el Order; un Shipment pending no tiene recursos que liberar.
    assert probe.changes() == {
        ("shipments", shipment.id): {"status", "actual_delivery"},
        ("orders", order.id): {"status"},
    }
    # Liberacion exclusivamente por apply_terminal_state; un unico commit; un unico evento DESPUES del commit,
    # con el id del Shipment; sin punto FIFO ni rollback.
    assert probe.events == [TERMINAL, "commit", "refresh", PUBLISH]
    assert probe.calls[TERMINAL] == [(shipment.id, OrderStatus.cancelled)]
    assert probe.calls[PUBLISH] == [(shipment.id, OrderStatus.cancelled)]
    assert probe.calls[POINT] == []
    # Orden de locks ya definido: Shipment -> Order (Vehicle y Driver se bloquean con su UPDATE, sin SELECT FOR UPDATE).
    assert probe.locked_tables == [{"shipments"}, {"orders"}]


@pytest.mark.parametrize("which", ["assigned", "in_transit"])
def test_patch_admin_cancels_an_active_order_and_releases_only_its_own_resources(client, db_session, world, probe, which):
    courier = getattr(world, which)
    other = world.in_transit if which == "assigned" else world.assigned
    expected_shipment_columns = {"status", "actual_delivery"} | ({"delay_risk_score"} if which == "in_transit" else set())

    response = _cancel(client, courier.order.id, _bearer(world.admin))

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    # Cambian exactamente el Shipment, su Order y el vehiculo y el conductor que referencia; nada mas.
    assert probe.changes() == {
        ("shipments", courier.shipment.id): expected_shipment_columns,
        ("orders", courier.order.id): {"status"},
        ("vehicles", courier.vehicle.id): {"status"},
        ("drivers", courier.driver.id): {"status"},
    }
    assert _persisted(db_session, Vehicle, courier.vehicle.id).status == VehicleStatus.available
    assert _persisted(db_session, Driver, courier.driver.id).status == DriverStatus.available
    assert _persisted(db_session, Shipment, courier.shipment.id).delay_risk_score is None
    # Los recursos del otro envio activo siguen ocupados.
    assert _persisted(db_session, Vehicle, other.vehicle.id).status == VehicleStatus.in_use
    assert _persisted(db_session, Driver, other.driver.id).status == DriverStatus.busy
    assert probe.events == [TERMINAL, "commit", "refresh", PUBLISH]
    assert probe.calls[PUBLISH] == [(courier.shipment.id, OrderStatus.cancelled)]
    assert probe.calls[POINT] == []
    assert probe.locked_tables == [{"shipments"}, {"orders"}]


def test_patch_admin_nonexistent_order_is_404_without_effects(client, world, probe):
    response = _cancel(client, world.ghost, _bearer(world.admin))

    assert response.status_code == 404
    assert response.json() == {"detail": "Pedido no encontrado"}
    probe.assert_nothing_changed()
    assert probe.events == []
    assert probe.locked_tables == [{"shipments"}]  # el Shipment se bloquea primero, como antes de este bloque


def test_patch_admin_order_without_shipment_is_409_without_effects(client, world, probe):
    response = _cancel(client, world.no_shipment.order.id, _bearer(world.admin))

    assert response.status_code == 409
    probe.assert_nothing_changed()
    assert probe.events == []


@pytest.mark.parametrize("requested", ["pending", "assigned", "in_transit", "delivered"])
def test_patch_admin_status_other_than_cancelled_is_400_without_effects(client, world, probe, requested):
    response = _cancel(client, world.assigned.order.id, _bearer(world.admin), requested)

    assert response.status_code == 400
    probe.assert_nothing_changed()
    assert probe.events == []


@pytest.mark.parametrize("terminal", [OrderStatus.delivered, OrderStatus.cancelled], ids=lambda s: s.value)
def test_patch_admin_terminal_shipment_is_400_without_effects(client, db_session, world, probe, terminal):
    courier = _make_courier(db_session, f"terminal-{terminal.value}", terminal)
    probe.rebase()

    response = _cancel(client, courier.order.id, _bearer(world.admin))

    assert response.status_code == 400
    probe.assert_nothing_changed()
    assert probe.events == []


@pytest.mark.parametrize("fields", [["vehicle_id"], ["vehicle_id", "driver_id", "assigned_at", "estimated_delivery"]], ids=["one-field", "four-fields"])
def test_patch_admin_pending_with_assignment_data_is_500_with_rollback_and_without_changes(
    client, db_session, world, probe, caplog, fields
):
    # Caso 6 del orden de resolucion: un Shipment pending con datos de asignacion cuyos recursos usa otro
    # Shipment activo (el escenario peligroso). Se revierte, no se repara ni se libera nada, y no se publica.
    pending = _make_pending(db_session, "anomalia")
    values = {
        "vehicle_id": world.assigned.vehicle.id,
        "driver_id": world.assigned.driver.id,
        "assigned_at": BASE,
        "estimated_delivery": BASE + timedelta(hours=4),
    }
    for name in fields:
        setattr(pending.shipment, name, values[name])
    db_session.commit()
    probe.rebase()

    response = _cancel(client, pending.order.id, _bearer(world.admin))

    assert response.status_code == 500
    probe.assert_nothing_changed()
    assert probe.events == ["rollback"]  # rollback explicito, ningun commit, sin estado terminal ni evento
    assert probe.locked_tables == [{"shipments"}]  # se detecta con la fila del Shipment ya bloqueada, antes de bloquear el Order
    _assert_active_resources_untouched(db_session, world)
    messages = [r.getMessage() for r in caplog.records if r.name == "cargoflow.orders"]
    assert len(messages) == 1
    assert str(pending.shipment.id) in messages[0]
    for name in values:
        assert (name in messages[0]) == (name in fields), name


@pytest.mark.parametrize("payload", [{"status": "enviado"}, {"status": "IN_TRANSIT"}, {"status": ""}, {}])
def test_patch_admin_invalid_status_is_422_without_effects(client, world, probe, payload):
    # Solo con identidad autorizada: el orden de 422 respecto de 401 y 403 no forma parte del contrato.
    response = client.patch(f"/api/orders/{world.pending.order.id}/status", json=payload, headers=_bearer(world.admin))

    assert response.status_code == 422
    probe.assert_nothing_changed()
    assert probe.events == []


def test_patch_admin_invalid_order_id_is_422(client, world, probe):
    response = client.patch("/api/orders/no-es-un-uuid/status", json={"status": "cancelled"}, headers=_bearer(world.admin))

    assert response.status_code == 422
    assert probe.events == []


# --------------------------------------------------------------------------------- 7. driver


@pytest.mark.parametrize("requested", ["cancelled", "delivered"])
@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_patch_driver_is_403_without_effects(client, db_session, world, probe, who, order, requested):
    user = world.driver if who == "driver_with_record" else world.nodriver

    response = _cancel(client, _order_id(world, order), _bearer(user), requested)

    assert response.status_code == 403
    # Antes de consultar o bloquear el Shipment o el Order: solo se lee `users`, no hay locks ni escrituras, y
    # no hay commit, rollback, estado terminal ni evento.
    probe.assert_rejected_before_the_business_logic()
    assert probe.calls[TERMINAL] == [] and probe.calls[PUBLISH] == []
    # El rechazo no libera recursos ni toca el envio: los vehiculos y conductores ocupados siguen ocupados.
    _assert_active_resources_untouched(db_session, world)


def test_patch_driver_with_driver_record_cannot_cancel_the_order_of_their_own_assigned_shipment(client, db_session, world, probe):
    own = world.assigned

    response = _cancel(client, own.order.id, _bearer(world.driver))

    assert response.status_code == 403
    probe.assert_rejected_before_the_business_logic()
    # Las lecturas de verificacion van DESPUES de la sonda: sus consultas no son actividad de la peticion.
    assert _persisted(db_session, Order, own.order.id).status == OrderStatus.assigned
    assert _persisted(db_session, Shipment, own.shipment.id).status == OrderStatus.assigned
    assert _persisted(db_session, Vehicle, own.vehicle.id).status == VehicleStatus.in_use
    assert _persisted(db_session, Driver, own.driver.id).status == DriverStatus.busy


@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
def test_patch_driver_403_is_identical_for_existing_and_nonexistent_orders(client, world, probe, who):
    """El driver no puede distinguir un pedido existente de uno inexistente, ni uno sin Shipment de otro con envio."""
    user = world.driver if who == "driver_with_record" else world.nodriver
    signatures = [
        _signature(_cancel(client, _order_id(world, order), _bearer(user), requested))
        for order in ORDERS
        for requested in ("cancelled", "delivered")
    ]

    assert all(signature[0] == 403 for signature in signatures)
    assert all(signature == signatures[0] for signature in signatures)
    probe.assert_rejected_before_the_business_logic()


def test_patch_driver_403_is_identical_with_and_without_driver_record(client, world):
    with_record = _cancel(client, world.ghost, _bearer(world.driver))
    without_record = _cancel(client, world.ghost, _bearer(world.nodriver))

    assert _signature(with_record) == _signature(without_record)


@pytest.mark.parametrize("order", ORDERS)
def test_patch_driver_403_body_does_not_leak_any_order(client, world, order):
    response = _cancel(client, _order_id(world, order), _bearer(world.driver))

    assert list(response.json()) == ["detail"]
    for existing in world.orders:
        for leaked in (str(existing.id), existing.customer_name, existing.origin_address):
            assert leaked not in response.text


def test_patch_authorization_precedes_the_resource_lookup_a_driver_never_sees_a_404_409_or_400(client, world):
    for order, expected_admin in (("ghost", 404), ("no_shipment", 409)):
        assert _cancel(client, _order_id(world, order), _bearer(world.driver)).status_code == 403
        assert _cancel(client, _order_id(world, order), _bearer(world.admin)).status_code == expected_admin
    # Un `status` valido que daria 400 a un admin da 403 a un driver.
    assert _cancel(client, world.assigned.order.id, _bearer(world.driver), "delivered").status_code == 403
    assert _cancel(client, world.assigned.order.id, _bearer(world.admin), "delivered").status_code == 400


# --------------------------------------------------------------------------------- 8. rol desconocido


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=lambda r: repr(r))
@pytest.mark.parametrize("order", ORDERS)
def test_patch_unknown_role_is_403_without_effects(client, db_session, world, probe, role, order):
    """Lista de permitidos: un usuario autenticado que no es admin ni driver no cancela pedidos."""
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = _cancel(client, _order_id(world, order))

    assert response.status_code == 403
    probe.assert_rejected_before_the_business_logic()
    # El stub reemplaza a get_current_user, asi que no se lee ni `users`: no se ejecuta ninguna sentencia.
    assert probe.statements == []
    _assert_active_resources_untouched(db_session, world)


@pytest.mark.parametrize("role", ["auditor", None], ids=lambda r: repr(r))
def test_patch_unknown_role_does_not_inherit_driver_permissions_even_with_a_driver_record(client, db_session, world, probe, role):
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.driver.id)

    assert _cancel(client, world.assigned.order.id).status_code == 403
    probe.assert_rejected_before_the_business_logic()
    _assert_active_resources_untouched(db_session, world)


@pytest.mark.parametrize("order", ORDERS)
def test_patch_unknown_role_403_is_identical_to_the_driver_403(client, world, order):
    driver_403 = _cancel(client, _order_id(world, order), _bearer(world.driver))
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")

    assert driver_403.status_code == 403
    assert _signature(_cancel(client, _order_id(world, order))) == _signature(driver_403)


# --------------------------------------------------------------------------------- 9. credenciales


@pytest.mark.parametrize("order", ORDERS)
def test_patch_missing_credentials_is_401_without_effects(client, world, probe, order):
    response = _cancel(client, _order_id(world, order))

    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_patch_invalid_jwt_is_401_without_effects(client, world, probe, name, order):
    response = _cancel(client, _order_id(world, order), _invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


def test_patch_401_is_identical_for_existing_and_nonexistent_orders(client, world):
    for headers in ({}, {"Authorization": "Bearer esto-no-es-un-jwt"}):
        signatures = [_signature(_cancel(client, _order_id(world, order), headers)) for order in ORDERS]

        assert signatures[0][0] == 401
        assert all(signature == signatures[0] for signature in signatures)


# --------------------------------------------------------------------------------- 10. API key (ruta humana)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_patch_api_key_alone_is_401_never_200_403_404_or_503(client, monkeypatch, world, probe, configured_key, sent_key, order):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _cancel(client, _order_id(world, order), {"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana, seccion 10.4). La identidad de servicio no cancela pedidos.
    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_patch_jwt_admin_plus_api_key_is_evaluated_by_the_jwt_alone(client, db_session, world, probe, service_key, api_key_header):
    headers = {**_bearer(world.admin), **api_key_header}

    # Sin ambiguedad: JWT + API key no es un 401; se evalua el JWT y el admin tiene el comportamiento normal.
    missing = _cancel(client, world.ghost, headers)
    cancelled = _cancel(client, world.assigned.order.id, headers)

    assert missing.status_code == 404
    assert cancelled.status_code == 200
    assert _persisted(db_session, Order, world.assigned.order.id).status == OrderStatus.cancelled
    assert _persisted(db_session, Vehicle, world.assigned.vehicle.id).status == VehicleStatus.available


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("who", ["driver_with_record", "driver_without_record"])
@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_patch_jwt_driver_plus_api_key_is_403_never_access(client, db_session, world, probe, service_key, api_key_header, who, order):
    user = world.driver if who == "driver_with_record" else world.nodriver

    response = _cancel(client, _order_id(world, order), {**_bearer(user), **api_key_header})

    # La API key valida no rescata a un driver ni cambia el resultado del JWT.
    assert response.status_code == 403
    probe.assert_rejected_before_the_business_logic()
    _assert_active_resources_untouched(db_session, world)


@pytest.mark.parametrize("order", ORDERS)
def test_patch_jwt_driver_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key, order):
    plain = _cancel(client, _order_id(world, order), _bearer(world.driver))
    with_key = _cancel(client, _order_id(world, order), {**_bearer(world.driver), **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_patch_invalid_jwt_plus_valid_api_key_is_401(client, world, probe, service_key, name, order):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    response = _cancel(client, _order_id(world, order), {**_invalid_credentials(world)[name], **service_key})

    assert response.status_code == 401
    probe.assert_rejected_before_the_business_logic()


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_patch_openapi_does_not_declare_the_service_api_key(client):
    """La ruta humana no acepta X-N8N-API-Key: no figura entre sus parametros ni su seguridad en OpenAPI."""
    operation = client.get("/openapi.json").json()["paths"]["/api/orders/{order_id}/status"]["patch"]

    names = {parameter["name"].lower() for parameter in operation.get("parameters", [])}
    assert "x-n8n-api-key" not in names
    # Su seguridad declarada es el bearer de los JWT humanos y nada mas.
    assert list(operation.get("security", [{}])[0]) == ["OAuth2PasswordBearer"]


# --------------------------------------------------------------------------------- 11. la dependencia aplicada


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/orders"),
        ("PATCH", "/api/orders/{order_id}/status"),
        # Las dos de lectura ya estaban restringidas (2E-2): aqui solo se comprueba que no se han tocado.
        ("GET", "/api/orders"),
        ("GET", "/api/orders/{order_id}"),
    ],
)
def test_every_order_route_uses_require_admin_identity(method, path):
    route = next(
        r
        for r in orders_module.router.routes
        if isinstance(r, APIRoute) and r.path == path and method in r.methods
    )
    calls = [dependency.call for dependency in route.dependant.dependencies]

    # La autenticacion del JWT llega solo a traves de require_admin_identity: ninguna de las cuatro rutas
    # depende directamente de get_current_user ni de otra dependencia de identidad (p. ej. la de servicio).
    assert require_admin_identity in calls
    assert get_current_user not in calls
    assert [c for c in calls if getattr(c, "__module__", "") == "app.deps"] == [require_admin_identity]
