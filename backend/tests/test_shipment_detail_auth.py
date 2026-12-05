"""Bloque 2D: control de propiedad de GET /api/shipments/{id} (spec secciones 7, 10.2, 10.4 y 14).

Ruta HUMANA (seccion 10.4): usa get_current_user y la API key de servicio se ignora siempre.
Matriz que fijan estas pruebas:

- admin: cualquier Shipment existente (200); inexistente, 404.
- driver: solo los suyos (Shipment.driver_id == su Driver.id). Un envio ajeno, uno inexistente y un
  driver sin Driver asociado dan el MISMO 403 (la propiedad se comprueba antes de la existencia; el
  404 solo lo ve un admin). Un Shipment pending tiene driver_id NULL y nunca es de un driver.
- sin credenciales o con una invalida: 401; API key sola: 401; JWT + API key: se evalua solo el JWT.
- el detalle no se limita por estado ni por dia operativo.
- la respuesta sigue siendo ShipmentOut.

Ninguna prueba fija el orden de 422 respecto de 401 o 403 (seccion 10.4).
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest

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
)

SERVICE_KEY = "clave-de-servicio-valida"

# Estados en los que un Shipment tiene conductor asignado (seccion 6). Un Shipment `pending` nunca lo
# tiene: su driver_id es NULL (los datos de asignacion se fijan atomicamente al asignar).
STATES_WITH_DRIVER = [
    OrderStatus.assigned,
    OrderStatus.in_transit,
    OrderStatus.delivered,
    OrderStatus.cancelled,
]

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


# ---------------------------------------------------------------------------------------- helpers


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _make_driver(db_session, user, name="Conductor"):
    driver = Driver(user_id=user.id, name=name, status=DriverStatus.available)
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
    return driver


def _make_shipment(db_session, driver, status=OrderStatus.assigned, actual_delivery=None):
    """Shipment con su Order; `driver=None` deja driver_id en NULL (como un pending)."""
    order = Order(
        customer_name="Cliente",
        origin_address="Origen",
        destination_address="Destino",
        priority=OrderPriority.normal,
        status=status,
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    shipment = Shipment(
        order_id=order.id,
        driver_id=driver.id if driver is not None else None,
        status=status,
        actual_delivery=actual_delivery,
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return shipment


def _bearer(user, scheme="Bearer"):
    token, _ = create_access_token(subject=str(user.id))
    return {"Authorization": f"{scheme} {token}"}


def _get(client, shipment_id, headers=None):
    return client.get(f"/api/shipments/{shipment_id}", headers=headers or {})


def _signature(response):
    """Todo lo que un cliente puede observar de una respuesta: codigo, cuerpo y cabeceras."""
    return response.status_code, response.json(), dict(response.headers)


@pytest.fixture()
def world(db_session):
    """Un admin, dos drivers con Driver, un driver sin Driver y tres envios.

    - owned: asignado al conductor `owner`.
    - foreign: asignado al conductor `other`.
    - pending: sin asignar (driver_id NULL).
    `ghost` es un UUID sin Shipment.
    """
    admin = _make_user(db_session, "admin-detalle@example.com", UserRole.admin)
    owner_user = _make_user(db_session, "propietario@example.com", UserRole.driver)
    owner = _make_driver(db_session, owner_user, "Propietario")
    other_user = _make_user(db_session, "ajeno@example.com", UserRole.driver)
    other = _make_driver(db_session, other_user, "Ajeno")
    nodriver = _make_user(db_session, "sin-driver@example.com", UserRole.driver)

    return SimpleNamespace(
        admin=admin,
        owner_user=owner_user,
        owner=owner,
        other_user=other_user,
        other=other,
        nodriver=nodriver,
        owned=_make_shipment(db_session, owner),
        foreign=_make_shipment(db_session, other),
        pending=_make_shipment(db_session, None, status=OrderStatus.pending),
        ghost=uuid.uuid4(),
    )


@pytest.fixture()
def service_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    return {"X-N8N-API-Key": SERVICE_KEY}


# --------------------------------------------------------------------------------- 1. admin


@pytest.mark.parametrize("status", list(OrderStatus), ids=lambda s: s.value)
def test_admin_can_get_any_existing_shipment(client, db_session, world, status):
    driver = None if status == OrderStatus.pending else world.other
    shipment = _make_shipment(db_session, driver, status=status)

    response = _get(client, shipment.id, _bearer(world.admin))

    assert response.status_code == 200
    assert response.json()["id"] == str(shipment.id)


def test_admin_can_get_assigned_and_unassigned_shipments(client, world):
    for shipment in (world.owned, world.foreign, world.pending):
        response = _get(client, shipment.id, _bearer(world.admin))
        assert response.status_code == 200
        assert response.json()["id"] == str(shipment.id)


def test_admin_nonexistent_shipment_is_404(client, world):
    response = _get(client, world.ghost, _bearer(world.admin))

    assert response.status_code == 404
    assert response.json() == {"detail": "Envio no encontrado"}


# --------------------------------------------------------------------------------- 2. driver propietario


@pytest.mark.parametrize("status", STATES_WITH_DRIVER, ids=lambda s: s.value)
def test_driver_can_get_own_shipment_in_every_status(client, db_session, world, status):
    # No hay limite por estado: la propiedad la fija driver_id (decision del bloque 2D).
    shipment = _make_shipment(db_session, world.owner, status=status)

    response = _get(client, shipment.id, _bearer(world.owner_user))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(shipment.id)
    assert body["driver_id"] == str(world.owner.id)
    assert body["status"] == status.value


@pytest.mark.parametrize("status", [OrderStatus.delivered, OrderStatus.cancelled], ids=lambda s: s.value)
def test_driver_can_get_own_terminal_shipment_from_a_previous_day(client, db_session, world, status):
    # A diferencia de la ruta del dia, el detalle no se limita al dia operativo en curso.
    shipment = _make_shipment(
        db_session, world.owner, status=status, actual_delivery=datetime(2020, 1, 1, 12, 0)
    )

    response = _get(client, shipment.id, _bearer(world.owner_user))

    assert response.status_code == 200
    assert response.json()["id"] == str(shipment.id)


def test_each_driver_gets_only_their_own_shipment(client, world):
    assert _get(client, world.owned.id, _bearer(world.owner_user)).status_code == 200
    assert _get(client, world.foreign.id, _bearer(world.other_user)).status_code == 200
    assert _get(client, world.foreign.id, _bearer(world.owner_user)).status_code == 403
    assert _get(client, world.owned.id, _bearer(world.other_user)).status_code == 403


def test_driver_accepts_lowercase_bearer_scheme(client, world):
    response = _get(client, world.owned.id, _bearer(world.owner_user, scheme="bearer"))

    assert response.status_code == 200


# --------------------------------------------------------------------------------- 3. driver sin acceso


def test_driver_cannot_get_a_shipment_of_another_driver(client, world):
    response = _get(client, world.foreign.id, _bearer(world.owner_user))

    assert response.status_code == 403


def test_driver_nonexistent_shipment_is_403_not_404(client, world):
    response = _get(client, world.ghost, _bearer(world.owner_user))

    assert response.status_code == 403


def test_driver_cannot_get_an_unassigned_shipment(client, world):
    # Un driver con Driver y un Shipment pending (driver_id NULL): nunca es suyo.
    response = _get(client, world.pending.id, _bearer(world.owner_user))

    assert response.status_code == 403


def test_driver_without_driver_record_cannot_get_a_shipment_assigned_to_another(client, world):
    response = _get(client, world.foreign.id, _bearer(world.nodriver))

    assert response.status_code == 403


def test_driver_without_driver_record_cannot_get_a_shipment_with_null_driver_id(client, world):
    # Caso critico: own_driver_id es None y Shipment.driver_id es NULL. Una comparacion `==` en
    # Python los daria por iguales y concederia acceso a todos los envios sin asignar.
    assert world.pending.driver_id is None

    response = _get(client, world.pending.id, _bearer(world.nodriver))

    assert response.status_code == 403
    assert str(world.pending.id) not in response.text


def test_driver_without_driver_record_cannot_get_any_shipment(client, db_session, world):
    shipments = [world.owned, world.foreign, world.pending]
    shipments += [
        _make_shipment(db_session, None if s == OrderStatus.pending else world.owner, status=s)
        for s in OrderStatus
    ]

    for shipment in shipments:
        assert _get(client, shipment.id, _bearer(world.nodriver)).status_code == 403
    assert _get(client, world.ghost, _bearer(world.nodriver)).status_code == 403


def test_driver_without_driver_record_nonexistent_shipment_is_403(client, world):
    response = _get(client, world.ghost, _bearer(world.nodriver))

    assert response.status_code == 403


# --------------------------------------------------------------------------------- 4. 403 indistinguible


def test_driver_403_is_identical_for_foreign_nonexistent_unassigned_and_no_driver(client, world):
    """El driver no puede distinguir los casos por codigo, cuerpo ni cabeceras (oraculo de existencia)."""
    headers = _bearer(world.owner_user)

    foreign = _get(client, world.foreign.id, headers)
    nonexistent = _get(client, world.ghost, headers)
    unassigned = _get(client, world.pending.id, headers)
    no_driver_existing = _get(client, world.foreign.id, _bearer(world.nodriver))
    no_driver_ghost = _get(client, world.ghost, _bearer(world.nodriver))

    assert foreign.status_code == 403
    expected = _signature(foreign)
    for response in (nonexistent, unassigned, no_driver_existing, no_driver_ghost):
        assert _signature(response) == expected


def test_driver_403_body_does_not_leak_the_shipment(client, world):
    response = _get(client, world.foreign.id, _bearer(world.owner_user))

    assert list(response.json()) == ["detail"]
    for leaked in (world.foreign.id, world.foreign.order_id, world.other.id):
        assert str(leaked) not in response.text


def test_no_driver_response_contains_a_shipment_of_another_driver(client, world):
    headers = _bearer(world.owner_user)

    for shipment in (world.owned, world.foreign, world.pending):
        response = _get(client, shipment.id, headers)
        for leaked in (world.foreign.id, world.foreign.order_id, world.other.id):
            assert str(leaked) not in response.text

    own = _get(client, world.owned.id, headers)
    assert own.status_code == 200
    assert own.json()["driver_id"] == str(world.owner.id)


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
        "other_secret": {"Authorization": f"Bearer {_signed(str(world.admin.id), secret='secreto-ajeno-' + 'a' * 32)}"},
        "sub_not_uuid": {"Authorization": f"Bearer {_signed('no-es-un-uuid')}"},
        "unknown_user": {"Authorization": f"Bearer {_signed(str(uuid.uuid4()))}"},
        "bearer_without_token": {"Authorization": "Bearer"},
        "bearer_trailing_space": {"Authorization": "Bearer "},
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
    "bearer_trailing_space",
    "empty_authorization",
    "basic_scheme",
    "token_without_scheme",
]


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
@pytest.mark.parametrize("target", ["existing", "nonexistent"])
def test_invalid_credential_is_401(client, world, name, target):
    shipment_id = world.owned.id if target == "existing" else world.ghost
    headers = _invalid_credentials(world)[name]

    response = _get(client, shipment_id, headers)

    assert response.status_code == 401


def test_invalid_credential_gives_the_same_401_for_existing_and_nonexistent(client, world):
    headers = {"Authorization": "Bearer esto-no-es-un-jwt"}

    existing = _get(client, world.owned.id, headers)
    nonexistent = _get(client, world.ghost, headers)

    assert existing.status_code == 401
    assert _signature(existing) == _signature(nonexistent)


@pytest.mark.parametrize("target", ["existing", "nonexistent"])
def test_missing_credentials_is_401(client, world, target):
    shipment_id = world.owned.id if target == "existing" else world.ghost

    response = _get(client, shipment_id)

    assert response.status_code == 401


def test_missing_credentials_gives_the_same_401_for_existing_and_nonexistent(client, world):
    existing = _get(client, world.owned.id)
    nonexistent = _get(client, world.ghost)

    assert existing.status_code == 401
    assert _signature(existing) == _signature(nonexistent)


# --------------------------------------------------------------------------------- 6. API key (ruta humana)


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", [SERVICE_KEY, "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
@pytest.mark.parametrize("target", ["existing", "nonexistent"])
def test_api_key_alone_is_401_never_200_403_404_or_503(
    client, monkeypatch, world, configured_key, sent_key, target
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)
    shipment_id = world.owned.id if target == "existing" else world.ghost

    response = _get(client, shipment_id, {"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin
    # N8N_API_KEY configurada (nunca 503 en una ruta humana, seccion 10.4).
    assert response.status_code == 401


@pytest.mark.parametrize(
    "api_key_header",
    [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}],
    ids=["valid_key", "wrong_key", "empty_key"],
)
def test_jwt_plus_api_key_admin_is_evaluated_by_the_jwt_alone(client, world, service_key, api_key_header):
    headers = {**_bearer(world.admin), **api_key_header}

    assert _get(client, world.foreign.id, headers).status_code == 200
    assert _get(client, world.pending.id, headers).status_code == 200
    assert _get(client, world.ghost, headers).status_code == 404


@pytest.mark.parametrize(
    "api_key_header",
    [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}],
    ids=["valid_key", "wrong_key", "empty_key"],
)
def test_jwt_plus_api_key_owner_driver_gets_own_shipment(client, world, service_key, api_key_header):
    headers = {**_bearer(world.owner_user), **api_key_header}

    response = _get(client, world.owned.id, headers)

    assert response.status_code == 200
    assert response.json()["id"] == str(world.owned.id)


@pytest.mark.parametrize(
    "api_key_header",
    [{"X-N8N-API-Key": SERVICE_KEY}, {"X-N8N-API-Key": "clave-incorrecta"}, {"X-N8N-API-Key": ""}],
    ids=["valid_key", "wrong_key", "empty_key"],
)
def test_jwt_plus_api_key_never_turns_a_driver_403_into_access(client, world, service_key, api_key_header):
    headers = {**_bearer(world.owner_user), **api_key_header}

    # Driver ajeno con API key valida: 403; la clave no concede acceso ni cambia el resultado.
    assert _get(client, world.foreign.id, headers).status_code == 403
    assert _get(client, world.pending.id, headers).status_code == 403
    assert _get(client, world.ghost, headers).status_code == 403
    no_driver = {**_bearer(world.nodriver), **api_key_header}
    assert _get(client, world.pending.id, no_driver).status_code == 403
    assert _get(client, world.foreign.id, no_driver).status_code == 403


def test_jwt_plus_api_key_403_is_identical_to_the_403_without_api_key(client, world, service_key):
    plain = _get(client, world.foreign.id, _bearer(world.owner_user))
    with_key = _get(client, world.foreign.id, {**_bearer(world.owner_user), **service_key})

    assert plain.status_code == 403
    assert _signature(with_key) == _signature(plain)


@pytest.mark.parametrize("name", INVALID_CREDENTIAL_NAMES)
def test_invalid_jwt_plus_valid_api_key_is_401(client, world, service_key, name):
    # La API key valida no rescata un JWT invalido (ni una cabecera Authorization mal formada).
    headers = {**_invalid_credentials(world)[name], **service_key}

    assert _get(client, world.owned.id, headers).status_code == 401
    assert _get(client, world.ghost, headers).status_code == 401


# --------------------------------------------------------------------------------- 7. fail-closed y contrato


def test_unknown_role_is_403(client, world):
    """Lista de permitidos: un rol que no es admin ni driver no consulta ningun envio."""
    stub = SimpleNamespace(id=uuid.uuid4(), role="auditor")
    app.dependency_overrides[get_current_user] = lambda: stub

    assert _get(client, world.owned.id).status_code == 403
    assert _get(client, world.ghost).status_code == 403


@pytest.mark.parametrize("who", ["admin", "driver"])
def test_response_keeps_the_shipment_out_contract(client, world, who):
    headers = _bearer(world.admin if who == "admin" else world.owner_user)

    body = _get(client, world.owned.id, headers).json()

    assert set(body) == SHIPMENT_OUT_KEYS
    assert "priority" not in body
    assert "assigned_at" not in body


def test_driver_and_admin_receive_the_same_body_for_an_owned_shipment(client, world):
    as_admin = _get(client, world.owned.id, _bearer(world.admin))
    as_driver = _get(client, world.owned.id, _bearer(world.owner_user))

    assert as_driver.json() == as_admin.json()


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_openapi_still_declares_shipment_out_for_the_detail(client):
    paths = client.get("/openapi.json").json()["paths"]

    schema = paths["/api/shipments/{shipment_id}"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]

    assert schema["$ref"].endswith("/ShipmentOut")
