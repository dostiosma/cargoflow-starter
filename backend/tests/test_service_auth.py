import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi import HTTPException

import app.routers.shipments as shipments_module
from app.auth import create_access_token
from app.config import settings
from app.deps import N8NServicePrincipal, get_n8n_service
from app.models import Order, OrderPriority, OrderStatus, Shipment, User, UserRole
from app.schemas import ShipmentOut


def test_n8n_service_accepts_valid_api_key(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", "test-service-key")

    principal = get_n8n_service(x_n8n_api_key="test-service-key")

    assert isinstance(principal, N8NServicePrincipal)
    assert principal.name == "n8n"


@pytest.mark.parametrize(
    "provided_key",
    [None, "incorrect-key", "clave-no-valida-ñ"],
)
def test_n8n_service_rejects_missing_or_invalid_key(
    monkeypatch, provided_key
):
    monkeypatch.setattr(settings, "n8n_api_key", "test-service-key")

    with pytest.raises(HTTPException) as exc:
        get_n8n_service(x_n8n_api_key=provided_key)

    assert exc.value.status_code == 401


@pytest.mark.parametrize("configured_key", ["", " ", "\t"])
def test_n8n_service_fails_when_api_key_is_not_configured(
    monkeypatch, configured_key
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    with pytest.raises(HTTPException) as exc:
        get_n8n_service(x_n8n_api_key="test-service-key")

    assert exc.value.status_code == 503


def test_n8n_service_without_key_is_401_even_if_not_configured(monkeypatch):
    # Seccion 10.4: sin credenciales la respuesta es 401 tambien sin N8N_API_KEY configurada;
    # el 503 es solo para una clave presentada.
    monkeypatch.setattr(settings, "n8n_api_key", "")

    with pytest.raises(HTTPException) as exc:
        get_n8n_service(x_n8n_api_key=None)

    assert exc.value.status_code == 401


def test_n8n_service_empty_key_never_authenticates(monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", "test-service-key")
    with pytest.raises(HTTPException) as configured:
        get_n8n_service(x_n8n_api_key="")
    assert configured.value.status_code == 401

    # Con N8N_API_KEY vacia, una clave vacia presentada tampoco autentica: 503 (falla cerrada).
    monkeypatch.setattr(settings, "n8n_api_key", "")
    with pytest.raises(HTTPException) as unconfigured:
        get_n8n_service(x_n8n_api_key="")
    assert unconfigured.value.status_code == 503


# ---------------------------------------------------------------------------
# PATCH /api/shipments/{id}/risk: autenticacion de la ruta de servicio (Bloque 2A, spec 10.4)
#
# Pruebas HTTP contra la aplicacion real. Todas envian un cuerpo valido ({"delay_risk_score": 0.9})
# y un Shipment in_transit, de modo que el resultado dependa solo de la autenticacion y no del
# orden de 422 respecto de 401 o 403 (que el spec no fija).
# ---------------------------------------------------------------------------

SERVICE_KEY = "clave-de-servicio-de-pruebas"
VALID_BODY = {"delay_risk_score": 0.9}
PREVIOUS_SCORE = 0.4


@pytest.fixture()
def publishers(monkeypatch):
    """Reemplaza ambos publishers del router: ninguna prueba toca Redis."""
    risk_alert = MagicMock()
    status_changed = MagicMock()
    monkeypatch.setattr(shipments_module, "publish_shipment_risk_alert", risk_alert)
    monkeypatch.setattr(shipments_module, "publish_shipment_status_changed", status_changed)
    return SimpleNamespace(risk_alert=risk_alert, status_changed=status_changed)


def _make_user(db_session, email, role):
    user = User(email=email, password_hash="no-se-verifica-en-estas-pruebas", role=role)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _token(subject, *, secret=None, expires_in=timedelta(minutes=5)):
    return jwt.encode(
        {"sub": str(subject), "exp": datetime.now(timezone.utc) + expires_in},
        secret or settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@pytest.fixture()
def tokens(db_session):
    admin = _make_user(db_session, "admin-servicio@example.com", UserRole.admin)
    driver = _make_user(db_session, "driver-servicio@example.com", UserRole.driver)
    return SimpleNamespace(
        admin=create_access_token(subject=str(admin.id))[0],
        driver=create_access_token(subject=str(driver.id))[0],
        expired=_token(admin.id, expires_in=timedelta(minutes=-1)),
        other_secret=_token(admin.id, secret="secreto-ajeno-" + "a" * 32),
        unknown_user=create_access_token(subject=str(uuid.uuid4()))[0],
        garbage="esto-no-es-un-jwt",
    )


def _make_shipment(db_session, status_value=OrderStatus.in_transit, score=PREVIOUS_SCORE):
    order = Order(
        customer_name="Cliente Servicio",
        origin_address="A",
        destination_address="B",
        priority=OrderPriority.normal,
        status=status_value,
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)
    shipment = Shipment(order_id=order.id, status=status_value, delay_risk_score=score)
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return shipment


@pytest.fixture()
def shipment(db_session):
    return _make_shipment(db_session)


def _patch_risk(client, shipment_id, headers):
    return client.patch(f"/api/shipments/{shipment_id}/risk", json=VALID_BODY, headers=headers)


def _assert_untouched(db_session, shipment, publishers, response):
    """El rechazo no cambia el score, no publica eventos y no filtra la clave de servicio."""
    db_session.refresh(shipment)
    assert shipment.delay_risk_score == PREVIOUS_SCORE
    publishers.risk_alert.assert_not_called()
    publishers.status_changed.assert_not_called()
    assert SERVICE_KEY not in response.text


def _bearer(token, scheme="Bearer"):
    return {"Authorization": f"{scheme} {token}"}


KEY = {"X-N8N-API-Key": SERVICE_KEY}

# (id, constructor de cabeceras, status con N8N_API_KEY configurada, status con N8N_API_KEY sin
# configurar). Sin configurar, una API key presentada (aunque este vacia) es 503 y todo lo demas
# conserva su resultado: la falta de configuracion no afecta a los usuarios humanos ni revela
# la configuracion a quien no presenta una clave.
MATRIX = [
    # --- 401: credencial ausente o invalida -------------------------------------------------
    ("no_credentials", lambda t: {}, 401, 401),
    ("jwt_garbage", lambda t: _bearer(t.garbage), 401, 401),
    ("jwt_expired", lambda t: _bearer(t.expired), 401, 401),
    ("jwt_signed_with_other_secret", lambda t: _bearer(t.other_secret), 401, 401),
    ("jwt_of_nonexistent_user", lambda t: _bearer(t.unknown_user), 401, 401),
    ("authorization_empty", lambda t: {"Authorization": ""}, 401, 401),
    ("scheme_basic", lambda t: {"Authorization": "Basic dXNlcjpwYXNz"}, 401, 401),
    ("scheme_token_with_valid_jwt", lambda t: _bearer(t.admin, "Token"), 401, 401),
    ("bearer_without_token", lambda t: {"Authorization": "Bearer"}, 401, 401),
    ("bearer_with_trailing_space_only", lambda t: {"Authorization": "Bearer "}, 401, 401),
    ("valid_jwt_without_scheme", lambda t: {"Authorization": t.admin}, 401, 401),
    ("api_key_invalid", lambda t: {"X-N8N-API-Key": "clave-incorrecta"}, 401, 503),
    ("api_key_empty", lambda t: {"X-N8N-API-Key": ""}, 401, 503),
    # --- 401: ambigua, por presencia de ambas cabeceras (precede a 503 y a validar nada) ------
    ("ambiguous_valid_jwt_and_valid_key", lambda t: {**_bearer(t.admin), **KEY}, 401, 401),
    ("ambiguous_valid_jwt_and_invalid_key", lambda t: {**_bearer(t.admin), "X-N8N-API-Key": "x"}, 401, 401),
    ("ambiguous_invalid_jwt_and_valid_key", lambda t: {**_bearer(t.garbage), **KEY}, 401, 401),
    ("ambiguous_valid_jwt_and_empty_key", lambda t: {**_bearer(t.admin), "X-N8N-API-Key": ""}, 401, 401),
    ("ambiguous_empty_authorization_and_valid_key", lambda t: {"Authorization": "", **KEY}, 401, 401),
    ("ambiguous_empty_authorization_and_empty_key", lambda t: {"Authorization": "", "X-N8N-API-Key": ""}, 401, 401),
    ("ambiguous_driver_jwt_and_valid_key", lambda t: {**_bearer(t.driver), **KEY}, 401, 401),
    # --- 403: identidad humana valida (nunca ejecuta la ruta), con cualquier mayuscula ------
    ("admin_jwt", lambda t: _bearer(t.admin), 403, 403),
    ("driver_jwt", lambda t: _bearer(t.driver), 403, 403),
    ("admin_jwt_scheme_lowercase", lambda t: _bearer(t.admin, "bearer"), 403, 403),
    ("admin_jwt_scheme_uppercase", lambda t: _bearer(t.admin, "BEARER"), 403, 403),
    ("driver_jwt_scheme_mixed_case", lambda t: _bearer(t.driver, "bEaReR"), 403, 403),
]
MATRIX_PARAMS = [pytest.param(headers, ok, no_key, id=name) for name, headers, ok, no_key in MATRIX]


@pytest.mark.parametrize("build_headers, expected_configured, _unconfigured", MATRIX_PARAMS)
def test_patch_risk_matrix_with_service_key_configured(
    client, db_session, shipment, tokens, publishers, monkeypatch,
    build_headers, expected_configured, _unconfigured,
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _patch_risk(client, shipment.id, build_headers(tokens))

    assert response.status_code == expected_configured
    _assert_untouched(db_session, shipment, publishers, response)


@pytest.mark.parametrize("configured_key", ["", "   ", "\t"], ids=["empty", "spaces", "tab"])
@pytest.mark.parametrize("build_headers, _configured, expected_unconfigured", MATRIX_PARAMS)
def test_patch_risk_matrix_with_service_key_not_configured(
    client, db_session, shipment, tokens, publishers, monkeypatch,
    configured_key, build_headers, _configured, expected_unconfigured,
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _patch_risk(client, shipment.id, build_headers(tokens))

    assert response.status_code == expected_unconfigured
    _assert_untouched(db_session, shipment, publishers, response)


def test_patch_risk_valid_api_key_updates_score_and_returns_shipment_out(
    client, db_session, shipment, publishers, monkeypatch
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _patch_risk(client, shipment.id, KEY)

    assert response.status_code == 200
    body = response.json()
    # Sigue siendo ShipmentOut: ni los campos de ShipmentListOut ni ningun otro.
    assert set(body) == set(ShipmentOut.model_fields)
    assert body["id"] == str(shipment.id)
    assert body["delay_risk_score"] == 0.9
    db_session.refresh(shipment)
    assert shipment.delay_risk_score == 0.9
    # risk_alert sigue publicandose (best-effort, despues del commit) con score > 0.7.
    publishers.risk_alert.assert_called_once_with(shipment.id, 0.9)
    publishers.status_changed.assert_not_called()


def test_patch_risk_api_key_header_name_is_case_insensitive(
    client, db_session, shipment, publishers, monkeypatch
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _patch_risk(client, shipment.id, {"x-n8n-api-key": SERVICE_KEY})

    assert response.status_code == 200
    db_session.refresh(shipment)
    assert shipment.delay_risk_score == 0.9


def test_patch_risk_valid_api_key_still_reaches_business_rules(
    client, db_session, publishers, monkeypatch
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    pending = _make_shipment(db_session, OrderStatus.pending, score=None)

    assert _patch_risk(client, uuid.uuid4(), KEY).status_code == 404
    assert _patch_risk(client, pending.id, KEY).status_code == 400
    db_session.refresh(pending)
    assert pending.delay_risk_score is None
    publishers.risk_alert.assert_not_called()


def test_patch_risk_authentication_precedes_existence_and_business_rules(
    client, db_session, tokens, publishers, monkeypatch
):
    # Precedencia de 10.4: 401 y 403 van antes que 404 y 400. Ni un Shipment inexistente ni uno
    # que no esta in_transit revelan nada a quien no es la identidad de servicio.
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    pending = _make_shipment(db_session, OrderStatus.pending, score=None)

    for target in (uuid.uuid4(), pending.id):
        assert _patch_risk(client, target, {}).status_code == 401
        assert _patch_risk(client, target, _bearer(tokens.garbage)).status_code == 401
        assert _patch_risk(client, target, _bearer(tokens.admin)).status_code == 403
        assert _patch_risk(client, target, _bearer(tokens.driver)).status_code == 403
    publishers.risk_alert.assert_not_called()


# ---------------------------------------------------------------------------
# PATCH /risk con un JWT de firma valida pero `sub` invalido (Bloque 2A, correccion final).
# Antes provocaba un 500 (la consulta a users se hacia con un `sub` que no es UUID); ahora es 401
# y un usuario real sigue siendo 403. Cuerpo valido y Shipment in_transit en todas las pruebas.
# ---------------------------------------------------------------------------


def _token_with_claims(claims):
    payload = {**claims, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


INVALID_SUB_CLAIMS = [
    pytest.param({"sub": "no-es-un-uuid"}, id="sub_not_uuid"),
    pytest.param({"sub": 12345}, id="sub_integer"),
    pytest.param({"sub": "12345"}, id="sub_numeric_string"),
    pytest.param({"sub": None}, id="sub_null"),
    pytest.param({}, id="sub_absent"),
    pytest.param({"sub": ""}, id="sub_empty"),
    pytest.param({"sub": "   "}, id="sub_spaces"),
    pytest.param({"sub": str(uuid.uuid4())[:-1]}, id="sub_uuid_one_char_short"),
    pytest.param({"sub": "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz"}, id="sub_uuid_shape_not_hex"),
]


@pytest.mark.parametrize("claims", INVALID_SUB_CLAIMS)
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["key_configured", "key_not_configured"])
def test_patch_risk_valid_signature_with_invalid_sub_is_401(
    client, db_session, shipment, publishers, monkeypatch, configured_key, claims
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _patch_risk(client, shipment.id, _bearer(_token_with_claims(claims)))

    assert response.status_code == 401
    assert response.json() == {"detail": "Credenciales invalidas"}
    _assert_untouched(db_session, shipment, publishers, response)


def test_patch_risk_valid_uuid_sub_of_nonexistent_user_is_401(
    client, db_session, shipment, publishers, monkeypatch
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _patch_risk(client, shipment.id, _bearer(_token_with_claims({"sub": str(uuid.uuid4())})))

    assert response.status_code == 401
    _assert_untouched(db_session, shipment, publishers, response)


@pytest.mark.parametrize("role", [UserRole.admin, UserRole.driver], ids=["admin", "driver"])
@pytest.mark.parametrize("to_sub", [str, lambda u: str(u).upper()], ids=["lowercase", "uppercase"])
def test_patch_risk_valid_uuid_sub_of_existing_user_is_403(
    client, db_session, shipment, publishers, monkeypatch, role, to_sub
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    user = _make_user(db_session, f"sub-{role.value}@example.com", role)

    response = _patch_risk(client, shipment.id, _bearer(_token_with_claims({"sub": to_sub(user.id)})))

    assert response.status_code == 403
    _assert_untouched(db_session, shipment, publishers, response)


def test_patch_risk_invalid_sub_with_api_key_is_still_ambiguous_401(
    client, db_session, shipment, publishers, monkeypatch
):
    # La ambiguedad se decide por presencia, antes de mirar el JWT: la correccion de `sub` no
    # altera la precedencia de 10.4.
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _patch_risk(
        client, shipment.id, {**_bearer(_token_with_claims({"sub": "no-es-un-uuid"})), **KEY}
    )

    assert response.status_code == 401
    _assert_untouched(db_session, shipment, publishers, response)


def test_patch_risk_valid_api_key_is_unaffected_by_the_sub_validation(
    client, db_session, shipment, publishers, monkeypatch
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _patch_risk(client, shipment.id, KEY)

    assert response.status_code == 200
    db_session.refresh(shipment)
    assert shipment.delay_risk_score == 0.9


def test_patch_risk_does_not_turn_a_database_error_into_401(
    client, db_session, shipment, publishers, monkeypatch
):
    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    user = _make_user(db_session, "bd-caida-servicio@example.com", UserRole.admin)
    token = create_access_token(subject=str(user.id))[0]

    def broken_query(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("base de datos caida"))

    monkeypatch.setattr(db_session, "query", broken_query)

    with pytest.raises(OperationalError):
        _patch_risk(client, shipment.id, _bearer(token))
