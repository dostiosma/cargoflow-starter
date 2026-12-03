import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from app.auth import create_access_token, hash_password
from app.config import settings
from app.deps import authenticate_jwt_user
from app.models import Driver, DriverStatus, User, UserRole


def test_login_success(client, db_session):
    user = User(
        email="conductor@example.com",
        password_hash=hash_password("clave-segura-123"),
        role=UserRole.driver,
    )
    db_session.add(user)
    db_session.commit()

    response = client.post(
        "/api/auth/login",
        json={"email": "conductor@example.com", "password": "clave-segura-123"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "access_token" in body
    assert body["token_type"] == "bearer"


def test_login_wrong_password(client, db_session):
    user = User(
        email="conductor2@example.com",
        password_hash=hash_password("clave-correcta"),
        role=UserRole.driver,
    )
    db_session.add(user)
    db_session.commit()

    response = client.post(
        "/api/auth/login",
        json={"email": "conductor2@example.com", "password": "clave-incorrecta"},
    )
    assert response.status_code == 401


def test_login_unknown_user(client, db_session):
    response = client.post(
        "/api/auth/login",
        json={"email": "nadie@example.com", "password": "cualquier-cosa"},
    )
    assert response.status_code == 401


# --- GET /api/auth/me (spec seccion 7, D8-A) ---


def _make_user(db_session, email, role):
    user = User(email=email, password_hash=hash_password("clave-segura-123"), role=role)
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


def _bearer(user):
    token, _ = create_access_token(subject=str(user.id))
    return {"Authorization": f"Bearer {token}"}


def test_me_requires_auth(client):
    response = client.get("/api/auth/me")
    assert response.status_code == 401


def test_me_rejects_garbage_token(client):
    response = client.get("/api/auth/me", headers={"Authorization": "Bearer esto-no-es-un-jwt"})
    assert response.status_code == 401


def test_me_rejects_token_signed_with_another_secret(client, db_session):
    user = _make_user(db_session, "firma-ajena@example.com", UserRole.driver)
    forged = jwt.encode(
        {"sub": str(user.id), "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        "secreto-ajeno-" + "a" * 32,
        algorithm=settings.jwt_algorithm,
    )

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_me_rejects_expired_token(client, db_session):
    user = _make_user(db_session, "expirado@example.com", UserRole.driver)
    expired = jwt.encode(
        {"sub": str(user.id), "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401


def test_me_rejects_valid_token_of_nonexistent_user(client):
    token, _ = create_access_token(subject=str(uuid.uuid4()))

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_me_driver_with_driver_returns_user_id_and_driver_id(client, db_session):
    user = _make_user(db_session, "conductor-me@example.com", UserRole.driver)
    driver = _make_driver(db_session, user, name="Carlos")

    response = client.get("/api/auth/me", headers=_bearer(user))
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == "conductor-me@example.com"
    assert body["role"] == "driver"
    assert body["driver_id"] == str(driver.id)
    # id es User.id y driver_id es Driver.id: no son el mismo valor
    assert body["id"] != body["driver_id"]


def test_me_admin_without_driver_returns_null_driver_id(client, db_session):
    user = _make_user(db_session, "admin-me@example.com", UserRole.admin)

    response = client.get("/api/auth/me", headers=_bearer(user))
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == "admin-me@example.com"
    assert body["role"] == "admin"
    assert "driver_id" in body
    assert body["driver_id"] is None


def test_me_driver_role_without_driver_returns_null_driver_id(client, db_session):
    user = _make_user(db_session, "sin-driver@example.com", UserRole.driver)

    response = client.get("/api/auth/me", headers=_bearer(user))
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["role"] == "driver"
    assert "driver_id" in body
    assert body["driver_id"] is None


def test_me_each_user_gets_own_driver_id(client, db_session):
    user_a = _make_user(db_session, "conductor-a@example.com", UserRole.driver)
    user_b = _make_user(db_session, "conductor-b@example.com", UserRole.driver)
    driver_a = _make_driver(db_session, user_a, name="Ana")
    driver_b = _make_driver(db_session, user_b, name="Beto")

    body_a = client.get("/api/auth/me", headers=_bearer(user_a)).json()
    body_b = client.get("/api/auth/me", headers=_bearer(user_b)).json()

    assert body_a["id"] == str(user_a.id)
    assert body_a["driver_id"] == str(driver_a.id)
    assert body_b["id"] == str(user_b.id)
    assert body_b["driver_id"] == str(driver_b.id)
    assert body_a["driver_id"] != body_b["driver_id"]


def test_me_response_has_exactly_the_contract_fields(client, db_session):
    user = _make_user(db_session, "campos@example.com", UserRole.driver)
    _make_driver(db_session, user)

    response = client.get("/api/auth/me", headers=_bearer(user))
    assert response.status_code == 200
    assert set(response.json().keys()) == {"id", "email", "role", "driver_id"}


def test_me_after_login_flow(client, db_session):
    user = _make_user(db_session, "flujo@example.com", UserRole.driver)
    driver = _make_driver(db_session, user, name="Flujo")

    login = client.post(
        "/api/auth/login",
        json={"email": "flujo@example.com", "password": "clave-segura-123"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == "flujo@example.com"
    assert body["role"] == "driver"
    assert body["driver_id"] == str(driver.id)


# ---------------------------------------------------------------------------
# Caracterizacion de get_current_user en una ruta humana (GET /api/auth/me).
# Bloque 2A: get_current_user NO cambia. Estas pruebas se escribieron y pasaron sobre el codigo
# previo al bloque; fijan lo que las rutas humanas hacen con el JWT y con X-N8N-API-Key
# (spec 10.1 y 10.4: en rutas humanas la API key se ignora siempre).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "bEaReR"])
def test_human_route_accepts_bearer_scheme_in_any_case(client, db_session, scheme):
    user = _make_user(db_session, "esquema@example.com", UserRole.admin)
    token, _ = create_access_token(subject=str(user.id))

    response = client.get("/api/auth/me", headers={"Authorization": f"{scheme} {token}"})

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)


@pytest.mark.parametrize(
    "authorization",
    ["", "Bearer", "Bearer ", "Basic dXNlcjpwYXNz", "Token abc", "RAW_TOKEN"],
    ids=["empty", "bearer_without_token", "bearer_trailing_space", "basic", "other_scheme", "token_without_scheme"],
)
def test_human_route_rejects_malformed_authorization_header(client, db_session, authorization):
    user = _make_user(db_session, "malformada@example.com", UserRole.admin)
    token, _ = create_access_token(subject=str(user.id))
    if authorization == "RAW_TOKEN":
        authorization = token  # JWT valido, pero sin el esquema Bearer

    response = client.get("/api/auth/me", headers={"Authorization": authorization})

    assert response.status_code == 401


def test_human_route_401_carries_www_authenticate_bearer(client):
    missing = client.get("/api/auth/me")
    invalid = client.get("/api/auth/me", headers={"Authorization": "Bearer esto-no-es-un-jwt"})

    assert missing.status_code == 401
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    assert invalid.status_code == 401
    assert invalid.headers["WWW-Authenticate"] == "Bearer"
    assert invalid.json() == {"detail": "Credenciales invalidas"}


@pytest.mark.parametrize(
    "api_key_header, expected",
    [
        pytest.param({"X-N8N-API-Key": "clave-de-servicio-valida"}, 200, id="jwt_plus_valid_key"),
        pytest.param({"X-N8N-API-Key": "clave-incorrecta"}, 200, id="jwt_plus_wrong_key"),
        pytest.param({"X-N8N-API-Key": ""}, 200, id="jwt_plus_empty_key"),
    ],
)
def test_human_route_ignores_api_key_when_jwt_is_present(
    client, db_session, monkeypatch, api_key_header, expected
):
    monkeypatch.setattr(settings, "n8n_api_key", "clave-de-servicio-valida")
    user = _make_user(db_session, "ignora-clave@example.com", UserRole.admin)
    headers = {**_bearer(user), **api_key_header}

    response = client.get("/api/auth/me", headers=headers)

    assert response.status_code == expected
    assert response.json()["id"] == str(user.id)


@pytest.mark.parametrize("configured_key", ["clave-de-servicio-valida", ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("sent_key", ["clave-de-servicio-valida", "clave-incorrecta", ""], ids=["valid", "wrong", "empty"])
def test_human_route_never_authenticates_with_api_key_alone(client, monkeypatch, configured_key, sent_key):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = client.get("/api/auth/me", headers={"X-N8N-API-Key": sent_key})

    # La API key se ignora: sin JWT es 401 siempre, tambien con la clave valida y sin N8N_API_KEY
    # configurada (nunca 503 en una ruta humana).
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Claim `sub` del JWT (Bloque 2A, correccion final). authenticate_jwt_user exige que `sub` sea un
# string con formato UUID: cualquier otro valor es 401 por _credentials_exception(), nunca un 500.
# Los JWT de estas pruebas estan firmados con el secreto correcto: lo unico invalido es `sub`.
# ---------------------------------------------------------------------------


def _token_with_claims(claims, *, secret=None):
    payload = {**claims, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    return jwt.encode(payload, secret or settings.jwt_secret, algorithm=settings.jwt_algorithm)


_NOT_A_UUID = "no-es-un-uuid"
INVALID_SUB_CLAIMS = [
    pytest.param({"sub": _NOT_A_UUID}, id="sub_not_uuid"),
    pytest.param({"sub": 12345}, id="sub_integer"),
    pytest.param({"sub": 1.5}, id="sub_float"),
    pytest.param({"sub": "12345"}, id="sub_numeric_string"),
    pytest.param({"sub": True}, id="sub_boolean"),
    pytest.param({"sub": None}, id="sub_null"),
    pytest.param({}, id="sub_absent"),
    pytest.param({"sub": ""}, id="sub_empty"),
    pytest.param({"sub": "   "}, id="sub_spaces"),
    pytest.param({"sub": ["a"]}, id="sub_list"),
    pytest.param({"sub": {"id": 1}}, id="sub_object"),
    pytest.param({"sub": str(uuid.uuid4())[:-1]}, id="sub_uuid_one_char_short"),
    pytest.param({"sub": str(uuid.uuid4()) + "0"}, id="sub_uuid_one_char_long"),
    pytest.param({"sub": "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz"}, id="sub_uuid_shape_not_hex"),
]

# Formas que no cumplen el formato canonico 8-4-4-4-12 que emite la app.
# uuid.UUID() también acepta llaves, URN y UUID sin guiones; los casos
# con espacios exteriores y guiones bajos se rechazan en el propio parser.
# Todos se consideran credenciales inválidas.
NON_CANONICAL_UUID_FORMS = [
    pytest.param(lambda u: "{" + str(u) + "}", id="braces"),
    pytest.param(lambda u: "urn:uuid:" + str(u), id="urn_prefix"),
    pytest.param(lambda u: u.hex, id="no_hyphens"),
    pytest.param(lambda u: " " + str(u), id="leading_space"),
    pytest.param(lambda u: str(u) + " ", id="trailing_space"),
    pytest.param(lambda u: str(u).replace("-", "_", 1), id="underscore_instead_of_hyphen"),
]


@pytest.mark.parametrize("claims", INVALID_SUB_CLAIMS)
def test_me_rejects_valid_signature_with_invalid_sub(client, claims):
    token = _token_with_claims(claims)

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    # Mismo contrato de errores que cualquier otro JWT invalido: 401, detail y WWW-Authenticate.
    assert response.status_code == 401
    assert response.json() == {"detail": "Credenciales invalidas"}
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("to_sub", NON_CANONICAL_UUID_FORMS)
def test_me_rejects_non_canonical_uuid_sub_of_an_existing_user(client, db_session, to_sub):
    user = _make_user(db_session, "no-canonico@example.com", UserRole.admin)
    token = _token_with_claims({"sub": to_sub(user.id)})

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_me_rejects_valid_uuid_sub_of_nonexistent_user(client):
    token = _token_with_claims({"sub": str(uuid.uuid4())})

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Credenciales invalidas"}


@pytest.mark.parametrize("to_sub", [str, lambda u: str(u).upper()], ids=["lowercase", "uppercase"])
def test_me_accepts_canonical_uuid_sub_of_an_existing_user(client, db_session, to_sub):
    user = _make_user(db_session, "sub-valido@example.com", UserRole.admin)
    token = _token_with_claims({"sub": to_sub(user.id)})

    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)


def test_authenticate_jwt_user_queries_with_the_validated_uuid():
    user_id = uuid.uuid4()
    captured = {}

    class FakeQuery:
        def filter(self, criterion):
            captured["criterion"] = criterion
            return self

        def first(self):
            return None

    db = MagicMock()
    db.query.return_value = FakeQuery()
    token = _token_with_claims({"sub": str(user_id).upper()})

    with pytest.raises(HTTPException) as exc:
        authenticate_jwt_user(token, db)

    assert exc.value.status_code == 401  # usuario inexistente
    bound = captured["criterion"].right.value
    assert isinstance(bound, uuid.UUID)  # se consulta con el UUID validado, no con el string
    assert bound == user_id


@pytest.mark.parametrize("claims", INVALID_SUB_CLAIMS)
def test_authenticate_jwt_user_does_not_query_the_database_for_an_invalid_sub(claims):
    db = MagicMock()

    with pytest.raises(HTTPException) as exc:
        authenticate_jwt_user(_token_with_claims(claims), db)

    assert exc.value.status_code == 401
    db.query.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [OperationalError("SELECT 1", {}, Exception("base de datos caida")), RuntimeError("fallo inesperado")],
    ids=["operational_error", "runtime_error"],
)
def test_authenticate_jwt_user_does_not_mask_database_errors(error):
    db = MagicMock()
    db.query.side_effect = error
    token = _token_with_claims({"sub": str(uuid.uuid4())})

    # Un fallo de infraestructura no es un fallo de autenticacion: se propaga (500), no se vuelve 401.
    with pytest.raises(type(error)):
        authenticate_jwt_user(token, db)


def test_me_does_not_turn_a_database_error_into_401(client, db_session, monkeypatch):
    user = _make_user(db_session, "bd-caida@example.com", UserRole.admin)
    token, _ = create_access_token(subject=str(user.id))

    def broken_query(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("base de datos caida"))

    monkeypatch.setattr(db_session, "query", broken_query)

    with pytest.raises(OperationalError):
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
