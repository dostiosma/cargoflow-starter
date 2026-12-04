"""POST /api/shipments/{id}/assign: autenticacion dual (Bloque 2B; secciones 7, 10.2 y 10.4 del spec).

Es una ruta doble: la ejecuta un admin (JWT) o la identidad de servicio de n8n (X-N8N-API-Key); un
usuario driver recibe 403. Estas pruebas cubren la matriz de autenticacion de la ruta y que las
reglas de negocio de /assign (404, idempotencia, 409 de la cola FIFO, 400 sin recursos) siguen
siendo las mismas para ambas identidades. No toca la logica de asignacion: solo verifica que, con
una identidad autorizada, la asignacion real ocurre y, con cualquier otra, no se modifica nada.

/assign no tiene cuerpo, asi que ninguna prueba depende del orden de 422 respecto de 401 o 403.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

import app.routers.shipments as shipments_module
from app.auth import create_access_token
from app.config import settings
from app.deps import N8NServicePrincipal, require_admin_or_service_identity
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

SERVICE_KEY = "clave-de-servicio-de-pruebas"
KEY = {"X-N8N-API-Key": SERVICE_KEY}
_BASE = datetime(2026, 1, 1, 8, 0, 0)  # UTC sin zona, como las columnas DateTime del modelo
RESPONSE_FIELDS = {"id", "order_id", "vehicle_id", "driver_id", "status", "message", "assignment_created"}


# ---------------------------------------------------------------------------
# Datos y fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def published(monkeypatch):
    """Reemplaza el publisher del evento de asignacion: ninguna prueba toca Redis."""
    fake = MagicMock()
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", fake)
    return fake


def _make_user(db, email, role):
    user = User(email=email, password_hash="no-se-verifica-en-estas-pruebas", role=role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_resources(db, count=1):
    vehicles, drivers = [], []
    for i in range(count):
        vehicles.append(
            Vehicle(
                plate=f"AUT-{i + 1:03d}",
                type=VehicleType.van,
                capacity_kg=1000,
                status=VehicleStatus.available,
                created_at=_BASE + timedelta(seconds=i),
            )
        )
        user = _make_user(db, f"conductor-recurso{i + 1}@example.com", UserRole.driver)
        drivers.append(
            Driver(
                user_id=user.id,
                name=f"Conductor {i + 1}",
                status=DriverStatus.available,
                created_at=_BASE + timedelta(seconds=i),
            )
        )
    db.add_all(vehicles + drivers)
    db.commit()
    return SimpleNamespace(vehicles=vehicles, drivers=drivers)


def _make_shipment(db, seconds):
    """Order + Shipment pending con created_at explicito (_BASE + seconds): fija el orden de la cola."""
    order = Order(
        customer_name="Cliente",
        origin_address="A",
        destination_address="B",
        priority=OrderPriority.normal,
        status=OrderStatus.pending,
        created_at=_BASE + timedelta(seconds=seconds),
    )
    db.add(order)
    db.flush()
    shipment = Shipment(order_id=order.id, status=OrderStatus.pending)
    db.add(shipment)
    db.commit()
    db.refresh(shipment)
    db.refresh(order)
    return shipment, order


@pytest.fixture()
def world(db_session):
    """Un vehiculo y un conductor disponibles y un unico Shipment pending (el siguiente de la cola)."""
    resources = _make_resources(db_session)
    shipment, order = _make_shipment(db_session, 1)
    return SimpleNamespace(
        shipment=shipment, order=order, vehicle=resources.vehicles[0], driver=resources.drivers[0]
    )


def _token(subject, *, secret=None, expires_in=timedelta(minutes=5)):
    return jwt.encode(
        {"sub": subject, "exp": datetime.now(timezone.utc) + expires_in},
        secret or settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@pytest.fixture()
def tokens(db_session):
    admin = _make_user(db_session, "admin-asignacion@example.com", UserRole.admin)
    driver = _make_user(db_session, "driver-asignacion@example.com", UserRole.driver)
    return SimpleNamespace(
        admin=create_access_token(subject=str(admin.id))[0],
        driver=create_access_token(subject=str(driver.id))[0],
        expired=_token(str(admin.id), expires_in=timedelta(minutes=-1)),
        other_secret=_token(str(admin.id), secret="secreto-ajeno-" + "a" * 32),
        unknown_user=create_access_token(subject=str(uuid.uuid4()))[0],
        sub_not_uuid=_token("no-es-un-uuid"),
        garbage="esto-no-es-un-jwt",
    )


def _bearer(token, scheme="Bearer"):
    return {"Authorization": f"{scheme} {token}"}


def _assign(client, shipment_id, headers=None):
    return client.post(f"/api/shipments/{shipment_id}/assign", headers=headers or {})


# ---------------------------------------------------------------------------
# Aserciones de resultado
# ---------------------------------------------------------------------------
def _assert_untouched(db_session, world, published, response):
    """Un rechazo no asigna nada, no publica eventos, no responde assignment_created y no filtra la clave."""
    for row in (world.shipment, world.order, world.vehicle, world.driver):
        db_session.refresh(row)
    assert world.shipment.status == OrderStatus.pending
    assert world.shipment.vehicle_id is None and world.shipment.driver_id is None
    assert world.shipment.assigned_at is None and world.shipment.estimated_delivery is None
    assert world.order.status == OrderStatus.pending
    assert world.vehicle.status == VehicleStatus.available
    assert world.driver.status == DriverStatus.available
    published.assert_not_called()
    body = response.json()
    assert not (isinstance(body, dict) and body.get("assignment_created") is True)
    assert SERVICE_KEY not in response.text


def _assert_assigned(db_session, world, published, response):
    """La asignacion real ocurrio: respuesta del contrato, recursos ocupados y un unico evento."""
    assert response.status_code == 200
    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert body["id"] == str(world.shipment.id)
    assert body["order_id"] == str(world.order.id)
    assert body["vehicle_id"] == str(world.vehicle.id)
    assert body["driver_id"] == str(world.driver.id)
    assert body["status"] == "assigned"
    assert body["assignment_created"] is True
    for row in (world.shipment, world.order, world.vehicle, world.driver):
        db_session.refresh(row)
    assert world.shipment.status == OrderStatus.assigned
    assert world.shipment.assigned_at is not None
    assert world.shipment.estimated_delivery == world.shipment.assigned_at + timedelta(hours=4)
    assert world.order.status == OrderStatus.assigned
    assert world.vehicle.status == VehicleStatus.in_use
    assert world.driver.status == DriverStatus.busy
    published.assert_called_once_with(world.shipment.id, world.shipment.status)
    assert SERVICE_KEY not in response.text


def _assert_outcome(db_session, world, published, response, expected):
    assert response.status_code == expected
    if expected == 200:
        _assert_assigned(db_session, world, published, response)
    else:
        _assert_untouched(db_session, world, published, response)


# ---------------------------------------------------------------------------
# Matriz de autenticacion (seccion 10.4, columna de ruta doble)
#
# (id, constructor de cabeceras, status con N8N_API_KEY configurada, status sin configurar). Sin
# configurar, una API key presentada (aunque este vacia) es 503, y todo lo demas conserva su
# resultado: la falta de configuracion no afecta a los usuarios humanos ni se revela a quien no
# presenta una clave. Un 200 significa que /assign asigno de verdad.
# ---------------------------------------------------------------------------
MATRIX = [
    # --- continua: admin con JWT valido (cualquier mayuscula del esquema) o servicio con clave ----
    ("admin_jwt", lambda t: _bearer(t.admin), 200, 200),
    ("admin_jwt_scheme_lowercase", lambda t: _bearer(t.admin, "bearer"), 200, 200),
    ("admin_jwt_scheme_uppercase", lambda t: _bearer(t.admin, "BEARER"), 200, 200),
    ("admin_jwt_scheme_mixed_case", lambda t: _bearer(t.admin, "bEaReR"), 200, 200),
    ("service_api_key_valid", lambda t: dict(KEY), 200, 503),
    # --- 403: identidad humana valida sin permiso (driver) ---------------------------------------
    ("driver_jwt", lambda t: _bearer(t.driver), 403, 403),
    ("driver_jwt_scheme_lowercase", lambda t: _bearer(t.driver, "bearer"), 403, 403),
    ("driver_jwt_scheme_mixed_case", lambda t: _bearer(t.driver, "bEaReR"), 403, 403),
    # --- 401: credencial ausente o invalida -------------------------------------------------------
    ("no_credentials", lambda t: {}, 401, 401),
    ("jwt_garbage", lambda t: _bearer(t.garbage), 401, 401),
    ("jwt_expired", lambda t: _bearer(t.expired), 401, 401),
    ("jwt_signed_with_other_secret", lambda t: _bearer(t.other_secret), 401, 401),
    ("jwt_of_nonexistent_user", lambda t: _bearer(t.unknown_user), 401, 401),
    ("jwt_sub_not_uuid", lambda t: _bearer(t.sub_not_uuid), 401, 401),
    ("authorization_empty", lambda t: {"Authorization": ""}, 401, 401),
    ("scheme_basic", lambda t: {"Authorization": "Basic dXNlcjpwYXNz"}, 401, 401),
    ("scheme_token_with_valid_admin_jwt", lambda t: _bearer(t.admin, "Token"), 401, 401),
    ("bearer_without_token", lambda t: {"Authorization": "Bearer"}, 401, 401),
    ("bearer_with_trailing_space_only", lambda t: {"Authorization": "Bearer "}, 401, 401),
    ("valid_admin_jwt_without_scheme", lambda t: {"Authorization": t.admin}, 401, 401),
    ("api_key_invalid", lambda t: {"X-N8N-API-Key": "clave-incorrecta"}, 401, 503),
    ("api_key_empty", lambda t: {"X-N8N-API-Key": ""}, 401, 503),
    # --- 401: ambigua, por presencia de ambas cabeceras (precede a 503 y a validar nada) ----------
    ("ambiguous_admin_jwt_and_valid_key", lambda t: {**_bearer(t.admin), **KEY}, 401, 401),
    ("ambiguous_admin_jwt_and_invalid_key", lambda t: {**_bearer(t.admin), "X-N8N-API-Key": "x"}, 401, 401),
    ("ambiguous_invalid_jwt_and_valid_key", lambda t: {**_bearer(t.garbage), **KEY}, 401, 401),
    ("ambiguous_admin_jwt_and_empty_key", lambda t: {**_bearer(t.admin), "X-N8N-API-Key": ""}, 401, 401),
    ("ambiguous_driver_jwt_and_valid_key", lambda t: {**_bearer(t.driver), **KEY}, 401, 401),
    ("ambiguous_empty_authorization_and_valid_key", lambda t: {"Authorization": "", **KEY}, 401, 401),
    ("ambiguous_empty_authorization_and_empty_key", lambda t: {"Authorization": "", "X-N8N-API-Key": ""}, 401, 401),
]
MATRIX_PARAMS = [pytest.param(headers, ok, no_key, id=name) for name, headers, ok, no_key in MATRIX]


@pytest.mark.parametrize("build_headers, expected_configured, _unconfigured", MATRIX_PARAMS)
def test_assign_auth_matrix_with_service_key_configured(
    client, db_session, world, tokens, published, monkeypatch, build_headers, expected_configured, _unconfigured
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _assign(client, world.shipment.id, build_headers(tokens))

    _assert_outcome(db_session, world, published, response, expected_configured)


@pytest.mark.parametrize("configured_key", ["", "   ", "\t"], ids=["empty", "spaces", "tab"])
@pytest.mark.parametrize("build_headers, _configured, expected_unconfigured", MATRIX_PARAMS)
def test_assign_auth_matrix_with_service_key_not_configured(
    client, db_session, world, tokens, published, monkeypatch,
    configured_key, build_headers, _configured, expected_unconfigured,
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _assign(client, world.shipment.id, build_headers(tokens))

    _assert_outcome(db_session, world, published, response, expected_unconfigured)


# ---------------------------------------------------------------------------
# La identidad de servicio ejecuta /assign con las mismas reglas que el admin
# ---------------------------------------------------------------------------
def test_service_identity_assignment_is_idempotent_and_publishes_once(
    client, db_session, world, published, monkeypatch
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    first = _assign(client, world.shipment.id, KEY)
    second = _assign(client, world.shipment.id, KEY)

    _assert_assigned(db_session, world, published, first)  # incluye un unico evento
    assert second.status_code == 200
    assert second.json()["assignment_created"] is False
    assert second.json()["status"] == "assigned"
    published.assert_called_once()  # la repeticion no publica de nuevo


def test_admin_and_service_get_the_same_response_contract(client, db_session, tokens, published, monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    _make_resources(db_session, count=2)
    first, _ = _make_shipment(db_session, 1)
    second, _ = _make_shipment(db_session, 2)

    by_admin = _assign(client, first.id, _bearer(tokens.admin))
    by_service = _assign(client, second.id, KEY)

    assert by_admin.status_code == 200 and by_service.status_code == 200
    assert set(by_admin.json()) == set(by_service.json()) == RESPONSE_FIELDS
    assert by_admin.json()["assignment_created"] is True
    assert by_service.json()["assignment_created"] is True
    assert published.call_count == 2


@pytest.mark.parametrize("identity", ["admin", "service"])
def test_business_rules_are_reachable_with_both_identities(
    client, db_session, tokens, published, monkeypatch, identity
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    headers = _bearer(tokens.admin) if identity == "admin" else dict(KEY)

    # 404: Shipment inexistente.
    assert _assign(client, uuid.uuid4(), headers).status_code == 404

    # 400: es el siguiente de la cola y no hay vehiculos ni conductores.
    first, _ = _make_shipment(db_session, 1)
    second, _ = _make_shipment(db_session, 2)
    no_resources = _assign(client, first.id, headers)
    assert no_resources.status_code == 400

    # 409: pending que no es el siguiente (aunque tampoco haya recursos).
    not_next = _assign(client, second.id, headers)
    assert not_next.status_code == 409

    for shipment in (first, second):
        db_session.refresh(shipment)
        assert shipment.status == OrderStatus.pending
        assert shipment.vehicle_id is None and shipment.driver_id is None
    published.assert_not_called()


def test_authentication_precedes_existence_and_queue_position(
    client, db_session, tokens, published, monkeypatch
):
    # Precedencia de 10.4: 401, 403 y 503 van antes que 404 y 409; un recurso inexistente o un
    # pendiente que no es el siguiente no revelan nada a quien no es admin ni servicio.
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    _make_resources(db_session)
    _make_shipment(db_session, 1)
    not_next, _ = _make_shipment(db_session, 2)

    for target in (uuid.uuid4(), not_next.id):
        assert _assign(client, target, {}).status_code == 401
        assert _assign(client, target, _bearer(tokens.garbage)).status_code == 401
        assert _assign(client, target, {**_bearer(tokens.admin), **KEY}).status_code == 401
        assert _assign(client, target, _bearer(tokens.driver)).status_code == 403
        assert _assign(client, target, {"X-N8N-API-Key": "clave-incorrecta"}).status_code == 401

    monkeypatch.setattr(settings, "n8n_api_key", "")
    for target in (uuid.uuid4(), not_next.id):
        assert _assign(client, target, KEY).status_code == 503

    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    assert _assign(client, uuid.uuid4(), _bearer(tokens.admin)).status_code == 404
    assert _assign(client, uuid.uuid4(), KEY).status_code == 404
    assert _assign(client, not_next.id, _bearer(tokens.admin)).status_code == 409
    assert _assign(client, not_next.id, KEY).status_code == 409
    published.assert_not_called()


# ---------------------------------------------------------------------------
# La dependencia nueva no altera el orden de bloqueos ni oculta errores de infraestructura
# ---------------------------------------------------------------------------
@pytest.fixture()
def sql_log(db_session, monkeypatch):
    """Sentencias SQL en orden, con un marcador en el momento en que /assign adquiere el punto FIFO."""
    log = []
    bind = db_session.get_bind()

    def before(conn, cursor, statement, parameters, context, executemany):
        log.append(statement)

    event.listen(bind, "before_cursor_execute", before)
    original = shipments_module.acquire_queue_point

    def wrapper(db):
        log.append("<<ACQUIRE>>")
        return original(db)

    monkeypatch.setattr(shipments_module, "acquire_queue_point", wrapper)
    try:
        yield log
    finally:
        event.remove(bind, "before_cursor_execute", before)


@pytest.mark.parametrize("identity", ["admin", "service"])
def test_authentication_reads_no_business_table_before_the_queue_point(
    client, db_session, world, tokens, published, sql_log, monkeypatch, identity
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    headers = _bearer(tokens.admin) if identity == "admin" else dict(KEY)
    shipment_id = world.shipment.id  # se lee antes de limpiar: un atributo expirado dispararia un SELECT
    sql_log.clear()

    assert _assign(client, shipment_id, headers).status_code == 200

    assert "<<ACQUIRE>>" in sql_log
    before_the_point = [s.lower() for s in sql_log[: sql_log.index("<<ACQUIRE>>")]]
    for statement in before_the_point:
        assert "shipments" not in statement and "orders" not in statement, statement
        assert "vehicles" not in statement and "drivers" not in statement, statement
    if identity == "service":
        assert before_the_point == []  # la API key no consulta la base de datos


def test_database_error_while_validating_the_jwt_is_not_turned_into_401(
    client, db_session, world, tokens, published, monkeypatch
):
    def broken_query(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("base de datos caida"))

    monkeypatch.setattr(db_session, "query", broken_query)

    with pytest.raises(OperationalError):
        _assign(client, world.shipment.id, _bearer(tokens.admin))


# ---------------------------------------------------------------------------
# La dependencia devuelve la identidad autenticada (la reutilizara GET /api/shipments)
# ---------------------------------------------------------------------------
def test_dependency_returns_the_admin_user_or_the_service_principal(db_session, tokens, monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    admin = require_admin_or_service_identity(
        authorization=f"Bearer {tokens.admin}", x_n8n_api_key=None, db=db_session
    )
    service = require_admin_or_service_identity(authorization=None, x_n8n_api_key=SERVICE_KEY, db=db_session)

    assert isinstance(admin, User) and admin.role == UserRole.admin
    assert isinstance(service, N8NServicePrincipal)
