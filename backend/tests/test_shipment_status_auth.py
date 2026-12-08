"""Bloque 2E-1: autorizacion de PATCH /api/shipments/{id}/status (spec secciones 6, 7, 10.2, 10.4 y 14).

Ruta HUMANA (seccion 10.4): usa get_current_user y la API key de servicio se ignora siempre.
Matriz que fijan estas pruebas:

- admin: cualquier Shipment existente; inexistente, 404.
- driver: solo los suyos (Shipment.driver_id == su Driver.id). Un envio ajeno, uno inexistente, un
  Shipment pending sin conductor y un driver sin Driver asociado dan el MISMO 403: la propiedad se
  comprueba antes de la existencia y de la transicion; el 404 solo lo ve un admin.
- un rol que no es admin ni driver: 403, sin heredar permisos de admin ni de driver.
- sin credenciales o con una invalida: 401; API key sola: 401; JWT + API key: se evalua solo el JWT.
- transiciones validas: assigned -> in_transit e in_transit -> delivered. Cualquier otra, 400.
- un 403 no modifica Shipment, Order, Vehicle ni Driver, no hace commit, no invoca el estado terminal,
  no toma ningun bloqueo FOR UPDATE y no publica eventos.
- los bloqueos del camino exitoso no cambian: solo se bloquea la fila del Shipment.

Los escenarios son coherentes con la seccion 6: un Shipment activo (assigned o in_transit) tiene
vehiculo `in_use`, conductor `busy`, assigned_at y estimated_delivery = assigned_at + 4 h; uno terminal
tiene recursos `available`, actual_delivery y sin delay_risk_score; uno pending no tiene ningun dato de
asignacion; y Order.status refleja siempre el estado del Shipment. Un conductor nunca tiene mas de un
Shipment activo.

Ninguna prueba fija el orden de 422 respecto de 401 o 403 (seccion 10.4).
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from sqlalchemy import event, inspect
from sqlalchemy.dialects import postgresql

import app.routers.shipments as shipments_module
from app.auth import create_access_token
from app.config import settings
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

SERVICE_KEY = "clave-de-servicio-valida"
BASE = datetime(2026, 12, 7, 8, 0, 0)

ACTIVE = (OrderStatus.assigned, OrderStatus.in_transit)
TERMINAL = (OrderStatus.delivered, OrderStatus.cancelled)
# Las unicas transiciones de esta ruta (seccion 6, «Maquina de estados operacional»).
VALID_TRANSITIONS = {
    OrderStatus.assigned: OrderStatus.in_transit,
    OrderStatus.in_transit: OrderStatus.delivered,
}
ALL_PAIRS = [(current, target) for current in OrderStatus for target in OrderStatus]
INVALID_PAIRS = [(c, t) for c, t in ALL_PAIRS if VALID_TRANSITIONS.get(c) != t]
VALID_PAIRS = [(c, t) for c, t in ALL_PAIRS if VALID_TRANSITIONS.get(c) == t]

# Campos exactos de ShipmentOut (seccion 7): ni `priority` ni `assigned_at` (los anade ShipmentListOut).
SHIPMENT_OUT_KEYS = {
    "id",
    "order_id",
    "vehicle_id",
    "driver_id",
    "estimated_delivery",
    "actual_delivery",
    "status",
    "delay_risk_score",
}


def _pair_id(pair):
    return f"{pair[0].value}->{pair[1].value}"


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_shipment(db_session, status, tag):
    """Shipment coherente en `status`, con su Order y, si no es pending, su conductor y vehiculo.

    Cada llamada crea su propio User/Driver/Vehicle: un conductor nunca tiene dos envios activos.
    Devuelve (user, driver, vehicle, order, shipment); user, driver y vehicle son None en pending.
    """
    user = driver = vehicle = None
    if status != OrderStatus.pending:
        active = status in ACTIVE
        user = _make_user(db_session, f"{tag}@example.com", UserRole.driver)
        vehicle = Vehicle(
            plate=f"{tag[:6].upper()}",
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
        origin_address="Origen",
        destination_address="Destino",
        priority=OrderPriority.normal,
        status=status,
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    assigned = status != OrderStatus.pending
    shipment = Shipment(
        order_id=order.id,
        vehicle_id=vehicle.id if vehicle is not None else None,
        driver_id=driver.id if driver is not None else None,
        assigned_at=BASE if assigned else None,
        estimated_delivery=BASE + timedelta(hours=4) if assigned else None,
        actual_delivery=BASE + timedelta(hours=2) if status in TERMINAL else None,
        status=status,
        delay_risk_score=0.9 if status == OrderStatus.in_transit else None,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return SimpleNamespace(
        user=user, driver=driver, vehicle=vehicle, order=order, shipment=shipment
    )


def _bearer(user, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user.id))
    return {"Authorization": f"{scheme} {token}"}


def _patch(client, shipment_id, target=OrderStatus.in_transit, headers=None):
    value = target.value if isinstance(target, OrderStatus) else target
    return client.patch(
        f"/api/shipments/{shipment_id}/status", json={"status": value}, headers=headers or {}
    )


def _signature(response):
    """Todo lo que un cliente puede observar de una respuesta: codigo, cuerpo y cabeceras."""
    return response.status_code, response.json(), dict(response.headers)


def _snapshot(db_session):
    """Todas las columnas de todas las filas de orders, shipments, vehicles y drivers, desde la BD."""
    db_session.expire_all()
    snapshot = {}
    for model in (Order, Shipment, Vehicle, Driver):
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
    """Observa los efectos de una peticion sobre la BD, el commit, el estado terminal, los eventos y los bloqueos."""

    def __init__(self, db_session, publish, terminal, commits, locks):
        self._db = db_session
        self.publish = publish
        self.terminal = terminal
        self._commits = commits
        self._locks = locks
        self.rebase()

    def rebase(self):
        """Fija el estado actual como linea base (tras crear mas datos dentro de una prueba)."""
        self.before = _snapshot(self._db)
        self.publish.reset_mock()
        self.terminal.reset_mock()
        self._commits.clear()
        self._locks.clear()

    @property
    def commits(self):
        return len(self._commits)

    @property
    def locked_tables(self):
        """Tablas sobre las que se emitio un SELECT ... FOR UPDATE (compilado para PostgreSQL)."""
        return [set(re.findall(r"FROM (\w+)", sql)) for sql in self._locks]

    def changes(self):
        return _changes(self.before, _snapshot(self._db))

    def assert_no_effects(self):
        """Comprueba que no hubo mutaciones, commits ni publicaciones.
	Los bloqueos se verifican por separado cuando corresponde.
	"""
        # Cambios pendientes en la sesion (autoflush esta desactivado en las pruebas) serian una
        # modificacion hecha antes de rechazar la peticion: expire_all() los descartaria sin verlos.
        assert not (self._db.dirty or self._db.new or self._db.deleted)
        assert self.changes() == {}
        self.publish.assert_not_called()
        self.terminal.assert_not_called()
        assert self.commits == 0


@pytest.fixture()
def world(db_session):
    """Un admin, dos drivers con un envio asignado cada uno, un driver sin Driver y un envio pending.

    - owned: assigned, del conductor `owner`.
    - foreign: assigned, del conductor `other`.
    - pending: sin asignar (sin conductor ni vehiculo).
    `ghost` es un UUID sin Shipment; `nodriver` es un usuario driver sin fila Driver.
    """
    admin = _make_user(db_session, "admin-estado@example.com", UserRole.admin)
    nodriver = _make_user(db_session, "sin-driver@example.com", UserRole.driver)
    owner = _make_shipment(db_session, OrderStatus.assigned, "propietario")
    other = _make_shipment(db_session, OrderStatus.assigned, "ajeno")
    pending = _make_shipment(db_session, OrderStatus.pending, "pendiente")
    return SimpleNamespace(
        admin=admin,
        nodriver=nodriver,
        owner=owner,
        other=other,
        pending=pending,
        owner_user=owner.user,
        other_user=other.user,
        owned=owner.shipment,
        foreign=other.shipment,
        pending_shipment=pending.shipment,
        ghost=uuid.uuid4(),
    )


@pytest.fixture()
def probe(db_session, world, monkeypatch):
    publish = MagicMock()
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", publish)
    terminal = MagicMock(wraps=shipments_module.apply_terminal_state)
    monkeypatch.setattr(shipments_module, "apply_terminal_state", terminal)

    commits = []
    real_commit = db_session.commit

    def counting_commit():
        commits.append(1)
        return real_commit()

    monkeypatch.setattr(db_session, "commit", counting_commit)

    locks = []

    def record_lock(orm_execute_state):
        if orm_execute_state.is_select:
            sql = str(orm_execute_state.statement.compile(dialect=postgresql.dialect()))
            if "FOR UPDATE" in sql:
                locks.append(sql)

    event.listen(db_session, "do_orm_execute", record_lock)
    try:
        yield Probe(db_session, publish, terminal, commits, locks)
    finally:
        event.remove(db_session, "do_orm_execute", record_lock)


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


def _row(snapshot, table, row_id):
    return snapshot[(table, row_id)]


# --------------------------------------------------------------------------------- 1. admin


@pytest.mark.parametrize("which", ["owned", "foreign"])
def test_admin_updates_any_existing_shipment_assigned_to_in_transit(client, world, probe, which):
    shipment = getattr(world, which)
    courier = world.owner if which == "owned" else world.other

    response = _patch(client, shipment.id, OrderStatus.in_transit, _bearer(world.admin))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(shipment.id)
    assert body["status"] == "in_transit"
    probe.publish.assert_called_once_with(shipment.id, OrderStatus.in_transit)
    # Solo cambian el estado del Shipment y el espejo en su Order: los recursos siguen ocupados.
    assert probe.changes() == {
        ("shipments", shipment.id): {"status"},
        ("orders", courier.order.id): {"status"},
    }
    assert probe.commits == 1
    probe.terminal.assert_not_called()


def test_admin_updates_in_transit_to_delivered_and_releases_only_its_own_resources(
    client, db_session, world, probe
):
    courier = _make_shipment(db_session, OrderStatus.in_transit, "entrega")
    probe.rebase()

    response = _patch(client, courier.shipment.id, OrderStatus.delivered, _bearer(world.admin))

    assert response.status_code == 200
    assert response.json()["status"] == "delivered"
    assert response.json()["delay_risk_score"] is None
    assert response.json()["actual_delivery"] is not None
    probe.publish.assert_called_once_with(courier.shipment.id, OrderStatus.delivered)
    probe.terminal.assert_called_once()
    # Cambian exactamente el Shipment, su Order y el vehiculo y el conductor que referencia; nada mas
    # (ni el envio, vehiculo o conductor de otros conductores).
    assert probe.changes() == {
        ("shipments", courier.shipment.id): {"status", "actual_delivery", "delay_risk_score"},
        ("orders", courier.order.id): {"status"},
        ("vehicles", courier.vehicle.id): {"status"},
        ("drivers", courier.driver.id): {"status"},
    }
    assert probe.commits == 1
    db_session.refresh(courier.vehicle)
    db_session.refresh(courier.driver)
    assert courier.vehicle.status == VehicleStatus.available
    assert courier.driver.status == DriverStatus.available


def test_admin_nonexistent_shipment_is_404_without_effects(client, world, probe):
    response = _patch(client, world.ghost, OrderStatus.in_transit, _bearer(world.admin))

    assert response.status_code == 404
    assert response.json() == {"detail": "Envio no encontrado"}
    probe.assert_no_effects()


@pytest.mark.parametrize("target", list(OrderStatus), ids=lambda s: s.value)
def test_admin_nonexistent_shipment_is_404_for_every_target(client, world, probe, target):
    assert _patch(client, world.ghost, target, _bearer(world.admin)).status_code == 404
    probe.assert_no_effects()


def test_admin_pending_shipment_cannot_leave_pending_through_this_route(client, world, probe):
    # pending solo sale de ese estado mediante /assign (seccion 6): 400, no 403 ni 404.
    response = _patch(client, world.pending_shipment.id, OrderStatus.in_transit, _bearer(world.admin))

    assert response.status_code == 400
    probe.assert_no_effects()


@pytest.mark.parametrize("pair", INVALID_PAIRS, ids=_pair_id)
def test_admin_invalid_transition_is_400_without_effects(client, db_session, world, probe, pair):
    current, target = pair
    courier = _make_shipment(db_session, current, "admin-invalida")
    probe.rebase()

    response = _patch(client, courier.shipment.id, target, _bearer(world.admin))

    assert response.status_code == 400
    probe.assert_no_effects()


@pytest.mark.parametrize("pair", VALID_PAIRS, ids=_pair_id)
def test_admin_valid_transitions_return_200(client, db_session, world, probe, pair):
    current, target = pair
    courier = _make_shipment(db_session, current, "admin-valida")
    probe.rebase()

    response = _patch(client, courier.shipment.id, target, _bearer(world.admin))

    assert response.status_code == 200
    assert response.json()["status"] == target.value


# --------------------------------------------------------------------------------- 2. driver propietario


def test_driver_updates_own_shipment_assigned_to_in_transit(client, world, probe):
    response = _patch(client, world.owned.id, OrderStatus.in_transit, _bearer(world.owner_user))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(world.owned.id)
    assert body["driver_id"] == str(world.owner.driver.id)
    assert body["status"] == "in_transit"
    probe.publish.assert_called_once_with(world.owned.id, OrderStatus.in_transit)
    assert probe.changes() == {
        ("shipments", world.owned.id): {"status"},
        ("orders", world.owner.order.id): {"status"},
    }
    assert probe.commits == 1


def test_driver_updates_own_shipment_in_transit_to_delivered_and_releases_only_own_resources(
    client, db_session, world, probe
):
    mine = _make_shipment(db_session, OrderStatus.in_transit, "entrega-propia")
    probe.rebase()

    response = _patch(client, mine.shipment.id, OrderStatus.delivered, _bearer(mine.user))

    assert response.status_code == 200
    assert response.json()["status"] == "delivered"
    probe.publish.assert_called_once_with(mine.shipment.id, OrderStatus.delivered)
    assert probe.changes() == {
        ("shipments", mine.shipment.id): {"status", "actual_delivery", "delay_risk_score"},
        ("orders", mine.order.id): {"status"},
        ("vehicles", mine.vehicle.id): {"status"},
        ("drivers", mine.driver.id): {"status"},
    }
    # El envio, el vehiculo y el conductor de los demas conductores siguen igual.
    after = _snapshot(db_session)
    for other in (world.owner, world.other):
        assert _row(after, "vehicles", other.vehicle.id) == _row(probe.before, "vehicles", other.vehicle.id)
        assert _row(after, "drivers", other.driver.id) == _row(probe.before, "drivers", other.driver.id)
        assert _row(after, "shipments", other.shipment.id) == _row(probe.before, "shipments", other.shipment.id)


@pytest.mark.parametrize("pair", VALID_PAIRS, ids=_pair_id)
def test_driver_valid_transitions_of_an_own_shipment_return_200(client, db_session, world, probe, pair):
    current, target = pair
    mine = _make_shipment(db_session, current, "propia-valida")
    probe.rebase()

    response = _patch(client, mine.shipment.id, target, _bearer(mine.user))

    assert response.status_code == 200
    assert response.json()["status"] == target.value


@pytest.mark.parametrize("pair", [p for p in INVALID_PAIRS if p[0] != OrderStatus.pending], ids=_pair_id)
def test_driver_invalid_transition_of_an_own_shipment_is_400_without_effects(
    client, db_session, world, probe, pair
):
    # La propiedad no depende del estado: el dueño de un envio delivered o cancelled recibe 400
    # (transicion no valida), no 403. Un Shipment pending no tiene dueño (ver mas abajo).
    current, target = pair
    mine = _make_shipment(db_session, current, "propia-invalida")
    probe.rebase()

    response = _patch(client, mine.shipment.id, target, _bearer(mine.user))

    assert response.status_code == 400
    probe.assert_no_effects()


def test_driver_cannot_skip_in_transit_or_cancel_own_shipment(client, world, probe):
    headers = _bearer(world.owner_user)

    assert _patch(client, world.owned.id, OrderStatus.delivered, headers).status_code == 400
    assert _patch(client, world.owned.id, OrderStatus.cancelled, headers).status_code == 400
    assert _patch(client, world.owned.id, OrderStatus.pending, headers).status_code == 400
    assert _patch(client, world.owned.id, OrderStatus.assigned, headers).status_code == 400
    probe.assert_no_effects()


def test_driver_accepts_lowercase_bearer_scheme(client, world, probe):
    response = _patch(client, world.owned.id, OrderStatus.in_transit, _bearer(world.owner_user, "bearer"))

    assert response.status_code == 200


def test_each_driver_updates_only_their_own_shipment(client, world):
    assert _patch(client, world.owned.id, headers=_bearer(world.owner_user)).status_code == 200
    assert _patch(client, world.foreign.id, headers=_bearer(world.other_user)).status_code == 200
    # Ya en in_transit: la propiedad se sigue aplicando antes que la transicion.
    assert _patch(client, world.foreign.id, OrderStatus.delivered, _bearer(world.owner_user)).status_code == 403
    assert _patch(client, world.owned.id, OrderStatus.delivered, _bearer(world.other_user)).status_code == 403
    assert _patch(client, world.owned.id, OrderStatus.delivered, _bearer(world.owner_user)).status_code == 200


# --------------------------------------------------------------------------------- 3. driver: el mismo 403


def _forbidden_cases(world):
    """(descripcion, cabeceras, id del envio) de los cuatro casos de 403 del driver, y mas variantes."""
    owner = _bearer(world.owner_user)
    nodriver = _bearer(world.nodriver)
    return {
        "foreign": (owner, world.foreign.id),
        "nonexistent": (owner, world.ghost),
        "pending_without_driver": (owner, world.pending_shipment.id),
        "no_driver_record_on_assigned": (nodriver, world.foreign.id),
        "no_driver_record_on_own_looking_shipment": (nodriver, world.owned.id),
        "no_driver_record_on_pending": (nodriver, world.pending_shipment.id),
        "no_driver_record_on_nonexistent": (nodriver, world.ghost),
    }


FORBIDDEN_CASE_NAMES = [
    "foreign",
    "nonexistent",
    "pending_without_driver",
    "no_driver_record_on_assigned",
    "no_driver_record_on_own_looking_shipment",
    "no_driver_record_on_pending",
    "no_driver_record_on_nonexistent",
]


@pytest.mark.parametrize("target", list(OrderStatus), ids=lambda s: s.value)
@pytest.mark.parametrize("case", FORBIDDEN_CASE_NAMES)
def test_driver_without_ownership_gets_403_without_any_effect(client, world, probe, case, target):
    headers, shipment_id = _forbidden_cases(world)[case]

    response = _patch(client, shipment_id, target, headers)

    assert response.status_code == 403
    probe.assert_no_effects()
    # Un 403 ni siquiera toma el bloqueo de la fila de un envio ajeno.
    assert probe.locked_tables == []


@pytest.mark.parametrize("state", [*ACTIVE, *TERMINAL], ids=lambda s: s.value)
@pytest.mark.parametrize("target", list(OrderStatus), ids=lambda s: s.value)
def test_driver_gets_403_for_a_foreign_shipment_in_every_state(client, db_session, world, probe, state, target):
    foreign = _make_shipment(db_session, state, "ajeno-estado")
    probe.rebase()

    response = _patch(client, foreign.shipment.id, target, _bearer(world.owner_user))

    assert response.status_code == 403
    probe.assert_no_effects()
    assert probe.locked_tables == []


def test_driver_403_is_identical_in_every_case_and_for_every_target(client, world, probe):
    """El driver no puede distinguir los casos por codigo, cuerpo ni cabeceras (oraculo de existencia)."""
    signatures = []
    for case in FORBIDDEN_CASE_NAMES:
        headers, shipment_id = _forbidden_cases(world)[case]
        for target in OrderStatus:
            response = _patch(client, shipment_id, target, headers)
            assert response.status_code == 403, (case, target)
            signatures.append(_signature(response))

    assert all(signature == signatures[0] for signature in signatures)
    probe.assert_no_effects()


def test_driver_403_body_does_not_leak_the_shipment(client, world):
    response = _patch(client, world.foreign.id, OrderStatus.in_transit, _bearer(world.owner_user))

    assert list(response.json()) == ["detail"]
    for leaked in (world.foreign.id, world.foreign.order_id, world.other.driver.id):
        assert str(leaked) not in response.text


def test_driver_without_driver_record_cannot_update_a_pending_shipment_with_null_driver_id(
    client, world, probe
):
    # Caso critico: own_driver_id es None y Shipment.driver_id es NULL. Una comparacion `==` los daria
    # por iguales y concederia acceso a todos los envios sin asignar.
    assert world.pending_shipment.driver_id is None

    response = _patch(client, world.pending_shipment.id, OrderStatus.in_transit, _bearer(world.nodriver))

    assert response.status_code == 403
    assert str(world.pending_shipment.id) not in response.text
    probe.assert_no_effects()


def test_driver_without_driver_record_cannot_update_any_shipment(client, db_session, world, probe):
    shipments = [world.owned, world.foreign, world.pending_shipment]
    shipments += [_make_shipment(db_session, state, f"sd-{state.value}").shipment for state in OrderStatus]
    probe.rebase()

    for shipment in shipments:
        for target in (OrderStatus.in_transit, OrderStatus.delivered):
            assert _patch(client, shipment.id, target, _bearer(world.nodriver)).status_code == 403
    probe.assert_no_effects()


def test_ownership_is_checked_before_the_transition(client, world, probe):
    owner = _bearer(world.owner_user)

    # Envio ajeno: 403 tambien con una transicion no valida (nunca 400) y con una valida.
    assert _patch(client, world.foreign.id, OrderStatus.delivered, owner).status_code == 403
    assert _patch(client, world.foreign.id, OrderStatus.cancelled, owner).status_code == 403
    assert _patch(client, world.foreign.id, OrderStatus.in_transit, owner).status_code == 403
    # Envio pending sin conductor: 403 con la transicion que daria 400 a un admin.
    assert _patch(client, world.pending_shipment.id, OrderStatus.in_transit, owner).status_code == 403
    probe.assert_no_effects()
    # El propietario, en cambio, llega a la validacion de la transicion.
    assert _patch(client, world.owned.id, OrderStatus.delivered, owner).status_code == 400


def test_ownership_is_checked_before_existence_and_the_same_request_is_404_only_for_an_admin(client, world):
    ghost_as_driver = _patch(client, world.ghost, OrderStatus.in_transit, _bearer(world.owner_user))
    ghost_as_admin = _patch(client, world.ghost, OrderStatus.in_transit, _bearer(world.admin))

    assert ghost_as_driver.status_code == 403
    assert ghost_as_admin.status_code == 404


def test_driver_never_sees_a_404_or_a_400_for_a_shipment_that_is_not_theirs(client, db_session, world):
    for state in OrderStatus:
        shipment = _make_shipment(db_session, state, f"nunca-{state.value}").shipment
        for target in OrderStatus:
            response = _patch(client, shipment.id, target, _bearer(world.owner_user))
            assert response.status_code == 403, (state, target)


# --------------------------------------------------------------------------------- 4. rol desconocido


def _stub_user(role, user_id=None):
    return SimpleNamespace(id=user_id or uuid.uuid4(), role=role)


UNKNOWN_ROLES = ["auditor", "superadmin", "ADMIN", "Driver", " admin", "", None]


@pytest.mark.parametrize("role", UNKNOWN_ROLES, ids=lambda r: repr(r))
@pytest.mark.parametrize("target", [OrderStatus.in_transit, OrderStatus.delivered], ids=lambda s: s.value)
@pytest.mark.parametrize("which", ["owned", "foreign", "pending", "ghost"])
def test_unknown_role_is_403_without_inheriting_admin_permissions(client, world, probe, role, target, which):
    """Lista de permitidos: un rol que no es admin ni driver no actualiza ningun envio."""
    shipment_id = {
        "owned": world.owned.id,
        "foreign": world.foreign.id,
        "pending": world.pending_shipment.id,
        "ghost": world.ghost,
    }[which]
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role)

    response = _patch(client, shipment_id, target)

    assert response.status_code == 403
    probe.assert_no_effects()
    assert probe.locked_tables == []


@pytest.mark.parametrize("role", ["auditor", None], ids=lambda r: repr(r))
def test_unknown_role_does_not_inherit_driver_permissions_even_with_a_driver_record(client, world, probe, role):
    # El usuario tiene una fila Driver con un envio asignado, pero su rol no es `driver`.
    app.dependency_overrides[get_current_user] = lambda: _stub_user(role, world.owner_user.id)

    assert _patch(client, world.owned.id, OrderStatus.in_transit).status_code == 403
    probe.assert_no_effects()


def test_unknown_role_403_is_identical_to_the_driver_403(client, world):
    driver_403 = _patch(client, world.foreign.id, OrderStatus.in_transit, _bearer(world.owner_user))
    app.dependency_overrides[get_current_user] = lambda: _stub_user("auditor")
    unknown_on_existing = _patch(client, world.owned.id, OrderStatus.in_transit)
    unknown_on_ghost = _patch(client, world.ghost, OrderStatus.in_transit)

    assert driver_403.status_code == 403
    assert _signature(unknown_on_existing) == _signature(driver_403)
    assert _signature(unknown_on_ghost) == _signature(driver_403)


# --------------------------------------------------------------------------------- 5. 401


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


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
@pytest.mark.parametrize("target", ["existing", "nonexistent"])
def test_invalid_credential_is_401_without_effects(client, world, probe, name, target):
    shipment_id = world.owned.id if target == "existing" else world.ghost

    response = _patch(client, shipment_id, OrderStatus.in_transit, _invalid_credentials(world)[name])

    assert response.status_code == 401
    probe.assert_no_effects()


@pytest.mark.parametrize("target", ["existing", "nonexistent"])
def test_missing_credentials_is_401_without_effects(client, world, probe, target):
    shipment_id = world.owned.id if target == "existing" else world.ghost

    response = _patch(client, shipment_id, OrderStatus.in_transit)

    assert response.status_code == 401
    probe.assert_no_effects()


def test_401_is_identical_for_existing_and_nonexistent_shipments(client, world):
    for headers in ({}, {"Authorization": "Bearer esto-no-es-un-jwt"}):
        existing = _patch(client, world.owned.id, OrderStatus.in_transit, headers)
        nonexistent = _patch(client, world.ghost, OrderStatus.in_transit, headers)

        assert existing.status_code == 401
        assert _signature(existing) == _signature(nonexistent)


# --------------------------------------------------------------------------------- 6. API key (ruta humana)


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
@pytest.mark.parametrize("target", ["existing", "nonexistent"])
def test_api_key_alone_is_401_never_200_403_404_or_503(
    client, monkeypatch, world, probe, configured_key, sent_key, target
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)
    shipment_id = world.owned.id if target == "existing" else world.ghost

    response = _patch(client, shipment_id, OrderStatus.in_transit, {"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana, seccion 10.4). La identidad de servicio no actualiza
    # estados de envios.
    assert response.status_code == 401
    probe.assert_no_effects()


API_KEY_HEADERS = [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}]
API_KEY_IDS = ["valid_key", "wrong_key", "empty_key"]


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_plus_api_key_admin_is_evaluated_by_the_jwt_alone(client, world, service_key, api_key_header):
    headers = {**_bearer(world.admin), **api_key_header}

    assert _patch(client, world.ghost, OrderStatus.in_transit, headers).status_code == 404
    assert _patch(client, world.pending_shipment.id, OrderStatus.in_transit, headers).status_code == 400
    assert _patch(client, world.foreign.id, OrderStatus.in_transit, headers).status_code == 200


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_plus_api_key_owner_driver_updates_own_shipment(client, world, service_key, api_key_header):
    headers = {**_bearer(world.owner_user), **api_key_header}

    response = _patch(client, world.owned.id, OrderStatus.in_transit, headers)

    assert response.status_code == 200
    assert response.json()["id"] == str(world.owned.id)


@pytest.mark.parametrize("api_key_header", API_KEY_HEADERS, ids=API_KEY_IDS)
def test_jwt_plus_api_key_never_turns_a_driver_403_into_access(client, world, probe, service_key, api_key_header):
    owner = {**_bearer(world.owner_user), **api_key_header}
    nodriver = {**_bearer(world.nodriver), **api_key_header}

    # Driver ajeno con API key valida: 403; la clave no concede acceso ni cambia el resultado.
    assert _patch(client, world.foreign.id, OrderStatus.in_transit, owner).status_code == 403
    assert _patch(client, world.pending_shipment.id, OrderStatus.in_transit, owner).status_code == 403
    assert _patch(client, world.ghost, OrderStatus.in_transit, owner).status_code == 403
    assert _patch(client, world.foreign.id, OrderStatus.in_transit, nodriver).status_code == 403
    assert _patch(client, world.pending_shipment.id, OrderStatus.in_transit, nodriver).status_code == 403
    probe.assert_no_effects()


def test_jwt_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key):
    plain = _patch(client, world.foreign.id, OrderStatus.in_transit, _bearer(world.owner_user))
    with_key = _patch(client, world.foreign.id, OrderStatus.in_transit, {**_bearer(world.owner_user), **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_plus_valid_api_key_is_401(client, world, probe, service_key, name):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    headers = {**_invalid_credentials(world)[name], **service_key}

    assert _patch(client, world.owned.id, OrderStatus.in_transit, headers).status_code == 401
    assert _patch(client, world.ghost, OrderStatus.in_transit, headers).status_code == 401
    probe.assert_no_effects()


# --------------------------------------------------------------------------------- 7. bloqueos


@pytest.mark.parametrize("who", ["admin", "driver"])
@pytest.mark.parametrize("pair", VALID_PAIRS, ids=_pair_id)
def test_successful_update_still_locks_only_the_shipment_row(client, db_session, world, probe, who, pair):
    """Los bloqueos del camino exitoso no cambian (seccion 6): solo se bloquea la fila del Shipment."""
    current, target = pair
    courier = _make_shipment(db_session, current, "bloqueo")
    probe.rebase()
    headers = _bearer(world.admin if who == "admin" else courier.user)

    response = _patch(client, courier.shipment.id, target, headers)

    assert response.status_code == 200
    assert probe.locked_tables == [{"shipments"}]


@pytest.mark.parametrize("pair", [p for p in INVALID_PAIRS if p[0] != OrderStatus.pending], ids=_pair_id)
def test_owner_with_invalid_transition_still_takes_the_shipment_lock_before_validating(
    client, db_session, world, probe, pair
):
    # El 400 se decide con la fila ya bloqueada, igual que antes de este bloque. Un Shipment pending
    # no tiene dueño, asi que no hay propietario que pruebe ese estado.
    current, target = pair
    courier = _make_shipment(db_session, current, "bloqueo-400")
    probe.rebase()

    response = _patch(client, courier.shipment.id, target, _bearer(courier.user))

    assert response.status_code == 400
    assert probe.locked_tables == [{"shipments"}]


def test_admin_404_and_400_decisions_are_still_taken_under_the_shipment_lock(client, world, probe):
    assert _patch(client, world.ghost, OrderStatus.in_transit, _bearer(world.admin)).status_code == 404
    assert probe.locked_tables == [{"shipments"}]

    probe.rebase()
    assert _patch(client, world.pending_shipment.id, OrderStatus.in_transit, _bearer(world.admin)).status_code == 400
    assert probe.locked_tables == [{"shipments"}]


# --------------------------------------------------------------------------------- 8. contrato


@pytest.mark.parametrize("who", ["admin", "driver"])
def test_response_keeps_the_shipment_out_contract(client, world, who):
    headers = _bearer(world.admin if who == "admin" else world.owner_user)

    body = _patch(client, world.owned.id, OrderStatus.in_transit, headers).json()

    assert set(body) == SHIPMENT_OUT_KEYS
    assert "priority" not in body
    assert "assigned_at" not in body


@pytest.mark.parametrize("who", ["admin", "driver"])
@pytest.mark.parametrize("payload", [{"status": "enviado"}, {"status": "IN_TRANSIT"}, {"status": ""}, {}])
def test_invalid_status_body_is_422_for_an_authorized_identity(client, world, probe, who, payload):
    # Solo con identidad autorizada (no compite ningun 401 ni 403): el orden de 422 respecto de
    # ellos no forma parte del contrato.
    headers = _bearer(world.admin if who == "admin" else world.owner_user)

    response = client.patch(f"/api/shipments/{world.owned.id}/status", json=payload, headers=headers)

    assert response.status_code == 422
    probe.assert_no_effects()


def test_invalid_shipment_id_is_422_for_an_admin(client, world, probe):
    response = client.patch(
        "/api/shipments/no-es-un-uuid/status", json={"status": "in_transit"}, headers=_bearer(world.admin)
    )

    assert response.status_code == 422
    probe.assert_no_effects()


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_openapi_still_declares_shipment_out_for_the_status_update(client):
    paths = client.get("/openapi.json").json()["paths"]

    schema = paths["/api/shipments/{shipment_id}/status"]["patch"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]

    assert schema["$ref"].endswith("/ShipmentOut")
