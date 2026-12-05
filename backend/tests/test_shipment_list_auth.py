"""GET /api/shipments: autenticacion dual y restricciones de consulta (Bloque 2C; secciones 7, 10.2 y 10.4).

Es una ruta doble: la consulta un admin (JWT, cualquier status valido o sin filtro) o la identidad de
servicio de n8n (X-N8N-API-Key, exclusivamente status=pending o status=in_transit); un usuario driver
recibe 403. El parametro `status` es opcional, aparece una sola vez y es exactamente uno de los cinco
valores del enum, en minusculas y sin espacios: cualquier otra cosa responde 422 y nunca se normaliza.

Como fija el spec (10.4), el orden del 422 de `status` frente a 401, 403 o 503 solo esta definido con un
admin o una identidad de servicio autenticados; ninguna prueba de este archivo lo fija con credencial
ausente, invalida, ambigua, servicio deshabilitado o driver. Las pruebas de precedencia usan siempre un
`status` valido (o ninguno), de modo que su resultado no dependa de ese orden.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from sqlalchemy.exc import OperationalError

from app.auth import create_access_token
from app.config import settings
from app.models import Order, OrderPriority, OrderStatus, Shipment, User, UserRole

SERVICE_KEY = "clave-de-servicio-de-pruebas"
KEY = {"X-N8N-API-Key": SERVICE_KEY}
_BASE = datetime(2026, 1, 1, 8, 0, 0)  # UTC sin zona, como las columnas DateTime del modelo
LIST_KEYS = {
    "id", "order_id", "vehicle_id", "driver_id", "estimated_delivery",
    "actual_delivery", "status", "delay_risk_score", "assigned_at", "priority",
}  # ShipmentListOut: los ocho campos de ShipmentOut mas assigned_at y priority (seccion 7)
FIVE_STATUSES = ["pending", "assigned", "in_transit", "delivered", "cancelled"]
SERVICE_ALLOWED = ["pending", "in_transit"]
SERVICE_FORBIDDEN = ["assigned", "delivered", "cancelled"]


# ---------------------------------------------------------------------------
# Datos y fixtures
# ---------------------------------------------------------------------------
def _make_user(db, email, role):
    user = User(email=email, password_hash="no-se-verifica-en-estas-pruebas", role=role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_shipment(db, status, seconds, priority=OrderPriority.normal):
    """Order + Shipment con created_at explicito (_BASE + seconds). Devuelve valores simples (sin ORM)."""
    order = Order(
        customer_name="Cliente",
        origin_address="A",
        destination_address="B",
        priority=priority,
        status=status,
        created_at=_BASE + timedelta(seconds=seconds),
    )
    db.add(order)
    db.flush()
    shipment = Shipment(order_id=order.id, status=status)
    if status in (OrderStatus.assigned, OrderStatus.in_transit):
        shipment.assigned_at = _BASE + timedelta(hours=1)
        shipment.estimated_delivery = _BASE + timedelta(hours=5)
    if status == OrderStatus.in_transit:
        shipment.delay_risk_score = 0.25
    db.add(shipment)
    db.commit()
    return SimpleNamespace(id=shipment.id, order_id=order.id, seconds=seconds, status=status, priority=priority)


@pytest.fixture()
def world(db_session):
    """Un envio por cada estado. El orden de insercion difiere deliberadamente del de created_at."""
    plan = [  # (estado, segundos de created_at, prioridad)
        (OrderStatus.pending, 30, OrderPriority.critical),
        (OrderStatus.assigned, 10, OrderPriority.high),
        (OrderStatus.in_transit, 20, OrderPriority.normal),
        (OrderStatus.delivered, 50, OrderPriority.normal),
        (OrderStatus.cancelled, 40, OrderPriority.high),
    ]
    made = [_make_shipment(db_session, st, sec, pr) for st, sec, pr in plan]
    by_status = {m.status.value: m for m in made}
    fifo_all = [str(m.id) for m in sorted(made, key=lambda m: (m.seconds, m.id))]
    all_ids = {str(m.id) for m in made} | {str(m.order_id) for m in made}
    return SimpleNamespace(by_status=by_status, fifo_all=fifo_all, all_ids=all_ids)


def _signed(subject, *, secret=None, expires_in=timedelta(minutes=5)):
    return jwt.encode(
        {"sub": subject, "exp": datetime.now(timezone.utc) + expires_in},
        secret or settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@pytest.fixture()
def tokens(db_session):
    admin = _make_user(db_session, "admin-lista@example.com", UserRole.admin)
    driver = _make_user(db_session, "driver-lista@example.com", UserRole.driver)
    return SimpleNamespace(
        admin=create_access_token(subject=str(admin.id))[0],
        driver=create_access_token(subject=str(driver.id))[0],
        expired=_signed(str(admin.id), expires_in=timedelta(minutes=-1)),
        other_secret=_signed(str(admin.id), secret="secreto-ajeno-" + "a" * 32),
        unknown_user=create_access_token(subject=str(uuid.uuid4()))[0],
        sub_not_uuid=_signed("no-es-un-uuid"),
        garbage="esto-no-es-un-jwt",
    )


def _bearer(token, scheme="Bearer"):
    return {"Authorization": f"{scheme} {token}"}


def _identity_headers(identity, tokens):
    return _bearer(tokens.admin) if identity == "admin" else dict(KEY)


def _list(client, headers=None, query=""):
    """Consulta con la cadena de query EXACTA (sin que el cliente la recodifique)."""
    return client.get("/api/shipments" + (f"?{query}" if query else ""), headers=headers or {})


# ---------------------------------------------------------------------------
# Aserciones de resultado
# ---------------------------------------------------------------------------
def _assert_no_data(response, world):
    """Un rechazo no expone envios: el cuerpo es un objeto con `detail`, sin ids ni la clave de servicio."""
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"detail"}
    for identifier in world.all_ids:
        assert identifier not in response.text
    assert SERVICE_KEY not in response.text


def _assert_ids(response, expected_ids):
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert [item["id"] for item in body] == list(expected_ids)


def _assert_outcome(response, world, expected, ids_if_ok):
    assert response.status_code == expected
    if expected == 200:
        _assert_ids(response, ids_if_ok)
    else:
        _assert_no_data(response, world)


def _assert_422_on_status(response, world):
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "status"]
    _assert_no_data(response, world)


# ---------------------------------------------------------------------------
# Matriz de autenticacion (seccion 10.4, columna de ruta doble), con status=pending
#
# (id, constructor de cabeceras, status con N8N_API_KEY configurada, status sin configurar). Sin
# configurar, una API key presentada (aunque este vacia) es 503, y todo lo demas conserva su resultado:
# la falta de configuracion no afecta a los usuarios humanos ni se revela a quien no presenta clave.
# Un 200 devuelve exactamente el envio pending; cualquier otro status no devuelve ningun dato.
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
def test_list_auth_matrix_with_service_key_configured(
    client, world, tokens, monkeypatch, build_headers, expected_configured, _unconfigured
):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _list(client, build_headers(tokens), "status=pending")

    _assert_outcome(response, world, expected_configured, [str(world.by_status["pending"].id)])


@pytest.mark.parametrize("configured_key", ["", "   ", "\t"], ids=["empty", "spaces", "tab"])
@pytest.mark.parametrize("build_headers, _configured, expected_unconfigured", MATRIX_PARAMS)
def test_list_auth_matrix_with_service_key_not_configured(
    client, world, tokens, monkeypatch, configured_key, build_headers, _configured, expected_unconfigured
):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _list(client, build_headers(tokens), "status=pending")

    _assert_outcome(response, world, expected_unconfigured, [str(world.by_status["pending"].id)])


# ---------------------------------------------------------------------------
# Administrador: sin filtro y con cualquiera de los cinco estados
# ---------------------------------------------------------------------------
def test_admin_without_filter_lists_every_shipment_in_fifo_order(client, world, tokens):
    response = _list(client, _bearer(tokens.admin))

    _assert_ids(response, world.fifo_all)
    assert {item["status"] for item in response.json()} == set(FIVE_STATUSES)


@pytest.mark.parametrize("status_value", FIVE_STATUSES)
def test_admin_can_query_every_valid_status(client, world, tokens, status_value):
    response = _list(client, _bearer(tokens.admin), f"status={status_value}")

    _assert_ids(response, [str(world.by_status[status_value].id)])
    assert response.json()[0]["status"] == status_value


# ---------------------------------------------------------------------------
# Servicio de n8n: exclusivamente pending e in_transit (seccion 10.2)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("status_value", SERVICE_ALLOWED)
def test_service_can_query_pending_and_in_transit(client, world, monkeypatch, status_value):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _list(client, KEY, f"status={status_value}")

    _assert_ids(response, [str(world.by_status[status_value].id)])


@pytest.mark.parametrize(
    "query",
    [pytest.param("", id="no_status")] + [pytest.param(f"status={s}", id=s) for s in SERVICE_FORBIDDEN],
)
def test_service_cannot_query_without_filter_or_with_a_forbidden_status(client, world, monkeypatch, query):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _list(client, KEY, query)

    assert response.status_code == 403
    _assert_no_data(response, world)


# ---------------------------------------------------------------------------
# Driver: 403 con y sin status, con la clave de servicio configurada o no
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["key_configured", "key_not_configured"])
@pytest.mark.parametrize(
    "query",
    [pytest.param("", id="no_status")] + [pytest.param(f"status={s}", id=s) for s in FIVE_STATUSES],
)
def test_driver_gets_403_with_and_without_status(client, world, tokens, monkeypatch, configured_key, query):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _list(client, _bearer(tokens.driver), query)

    assert response.status_code == 403
    _assert_no_data(response, world)


# ---------------------------------------------------------------------------
# Validacion de `status` con un admin y con la identidad de servicio autenticados (seccion 7)
# ---------------------------------------------------------------------------
INVALID_VALUE_QUERIES = [
    pytest.param("status=no_existe", id="unknown"),
    pytest.param("status=pend", id="prefix_of_a_valid_value"),
    pytest.param("status=pendingx", id="valid_value_plus_suffix"),
    pytest.param("status=null", id="literal_null"),
    pytest.param("status=1", id="numeric"),
    pytest.param("status=in-transit", id="hyphen_instead_of_underscore"),
    pytest.param("status=", id="empty"),
    pytest.param("status", id="no_equals_sign"),
    pytest.param("status=PENDING", id="uppercase"),
    pytest.param("status=Pending", id="capitalized"),
    pytest.param("status=IN_TRANSIT", id="uppercase_in_transit"),
    pytest.param("status=In_Transit", id="mixed_case_in_transit"),
    pytest.param("status=%20pending", id="leading_space"),
    pytest.param("status=pending%20", id="trailing_space"),
    pytest.param("status=%20pending%20", id="surrounding_spaces"),
    pytest.param("status=in%20transit", id="inner_space"),
    pytest.param("status=+pending", id="plus_decoded_as_space"),
    pytest.param("status=%20", id="only_a_space"),
    pytest.param("status=pending%09", id="trailing_tab"),
    pytest.param("status=pending%0A", id="trailing_newline"),
    pytest.param("status=pending%0D", id="trailing_carriage_return"),
    pytest.param("status=%C2%A0pending", id="leading_no_break_space"),
]

REPEATED_QUERIES = [
    pytest.param("status=pending&status=pending", id="same_value_twice"),
    pytest.param("status=pending&status=pending&status=pending", id="same_value_three_times"),
    pytest.param("status=pending&status=in_transit", id="two_valid_values_allowed_to_service"),
    pytest.param("status=in_transit&status=pending", id="two_valid_values_reversed"),
    pytest.param("status=pending&status=assigned&status=in_transit&status=delivered&status=cancelled", id="all_five"),
    pytest.param("status=assigned&status=delivered&status=cancelled", id="all_valid_forbidden_to_service"),
    pytest.param("status=assigned&status=assigned", id="forbidden_to_service_twice"),
    pytest.param("status=assigned&status=pending", id="forbidden_then_allowed"),
    pytest.param("status=pending&status=assigned", id="allowed_then_forbidden"),
    pytest.param("status=pending&status=no_existe", id="valid_then_unknown"),
    pytest.param("status=no_existe&status=pending", id="unknown_then_valid"),
    pytest.param("status=pending&status=", id="valid_then_empty"),
    pytest.param("status=&status=pending", id="empty_then_valid"),
    pytest.param("status=pending&status=PENDING", id="valid_then_uppercase"),
    pytest.param("status=PENDING&status=pending", id="uppercase_then_valid"),
    pytest.param("status=foo&status=bar", id="two_unknown_values"),
    pytest.param("status=&status=", id="empty_twice"),
    pytest.param("status=pending&other=1&status=in_transit", id="repeated_with_another_parameter_in_between"),
]


@pytest.mark.parametrize("identity", ["admin", "service"])
@pytest.mark.parametrize("query", INVALID_VALUE_QUERIES)
def test_invalid_status_values_are_422_and_never_normalized(client, world, tokens, monkeypatch, identity, query):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _list(client, _identity_headers(identity, tokens), query)

    _assert_422_on_status(response, world)


@pytest.mark.parametrize("identity", ["admin", "service"])
@pytest.mark.parametrize("query", REPEATED_QUERIES)
def test_repeated_status_is_422_whatever_the_values(client, world, tokens, monkeypatch, identity, query):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _list(client, _identity_headers(identity, tokens), query)

    # Con la identidad de servicio es 422, nunca 403, aunque el valor repetido no este autorizado; y no
    # depende de que valor conserve el framework (el ultimo valido de `assigned&pending` no se acepta).
    _assert_422_on_status(response, world)


def test_a_status_written_once_is_still_accepted(client, world, tokens, monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    # Contraste de las pruebas anteriores: la comprobacion de repetidos no rechaza un unico `status`,
    # tampoco junto a otros parametros desconocidos.
    for headers in (_bearer(tokens.admin), dict(KEY)):
        _assert_ids(_list(client, headers, "other=1&status=pending"), [str(world.by_status["pending"].id)])


# ---------------------------------------------------------------------------
# Precedencia de 10.4 con un status valido pero no autorizado para el servicio, o sin status
# ---------------------------------------------------------------------------
PRECEDENCE = [
    # (id, constructor de cabeceras, con N8N_API_KEY configurada, sin configurar)
    ("no_credentials", lambda t: {}, 401, 401),
    ("jwt_garbage", lambda t: _bearer(t.garbage), 401, 401),
    ("admin_jwt", lambda t: _bearer(t.admin), 200, 200),
    ("driver_jwt", lambda t: _bearer(t.driver), 403, 403),
    ("service_valid_key", lambda t: dict(KEY), 403, 503),
    ("service_invalid_key", lambda t: {"X-N8N-API-Key": "clave-incorrecta"}, 401, 503),
    ("service_empty_key", lambda t: {"X-N8N-API-Key": ""}, 401, 503),
    ("ambiguous_admin_jwt_and_valid_key", lambda t: {**_bearer(t.admin), **KEY}, 401, 401),
    ("ambiguous_invalid_jwt_and_valid_key", lambda t: {**_bearer(t.garbage), **KEY}, 401, 401),
    ("ambiguous_both_empty", lambda t: {"Authorization": "", "X-N8N-API-Key": ""}, 401, 401),
]
PRECEDENCE_PARAMS = [pytest.param(headers, ok, no_key, id=name) for name, headers, ok, no_key in PRECEDENCE]
FORBIDDEN_FOR_SERVICE_QUERIES = [pytest.param("", id="no_status"), pytest.param("status=assigned", id="assigned")]


def _expected_ids_for(world, query):
    return world.fifo_all if query == "" else [str(world.by_status["assigned"].id)]


@pytest.mark.parametrize("query", FORBIDDEN_FOR_SERVICE_QUERIES)
@pytest.mark.parametrize("build_headers, expected_configured, _unconfigured", PRECEDENCE_PARAMS)
def test_precedence_with_key_configured(
    client, world, tokens, monkeypatch, query, build_headers, expected_configured, _unconfigured
):
    # 401 (ausente, invalida o ambigua) precede al 403; el 403 por estado no permitido al servicio solo
    # llega con una identidad de servicio ya autenticada.
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)

    response = _list(client, build_headers(tokens), query)

    _assert_outcome(response, world, expected_configured, _expected_ids_for(world, query))


@pytest.mark.parametrize("configured_key", ["", "   ", "\t"], ids=["empty", "spaces", "tab"])
@pytest.mark.parametrize("query", FORBIDDEN_FOR_SERVICE_QUERIES)
@pytest.mark.parametrize("build_headers, _configured, expected_unconfigured", PRECEDENCE_PARAMS)
def test_precedence_with_key_not_configured(
    client, world, tokens, monkeypatch, configured_key, query, build_headers, _configured, expected_unconfigured
):
    # El 503 (servicio deshabilitado) precede al 403 por estado; los usuarios humanos no se ven afectados.
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = _list(client, build_headers(tokens), query)

    _assert_outcome(response, world, expected_unconfigured, _expected_ids_for(world, query))


# ---------------------------------------------------------------------------
# Se conservan el contrato ShipmentListOut y el orden FIFO, tambien para la identidad de servicio
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("status_value", SERVICE_ALLOWED)
def test_service_and_admin_receive_the_same_shipment_list_out(client, world, tokens, monkeypatch, status_value):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    expected = world.by_status[status_value]

    by_service = _list(client, KEY, f"status={status_value}")
    by_admin = _list(client, _bearer(tokens.admin), f"status={status_value}")

    assert by_service.status_code == by_admin.status_code == 200
    assert by_service.json() == by_admin.json()  # mismo contenido, mismo orden y mismo texto de fechas
    [item] = by_service.json()
    assert set(item) == LIST_KEYS  # ni mas ni menos campos que ShipmentListOut
    assert item["id"] == str(expected.id) and item["order_id"] == str(expected.order_id)
    assert item["status"] == status_value
    assert item["priority"] == expected.priority.value  # procede de Order.priority
    if status_value == "pending":
        assert item["assigned_at"] is None and item["estimated_delivery"] is None
    else:
        assert item["assigned_at"] is not None and item["estimated_delivery"] is not None
        assert item["delay_risk_score"] == 0.25


def test_fifo_order_is_preserved_for_admin_and_service(client, db_session, tokens, monkeypatch):
    monkeypatch.setattr(settings, "n8n_api_key", SERVICE_KEY)
    # La insercion no sigue el orden de created_at, y cinco pending comparten created_at: se desempatan
    # por shipments.id ascendente (seccion 7, «Orden de GET /api/shipments»).
    plan = [
        (OrderStatus.pending, 50), (OrderStatus.pending, 10), (OrderStatus.pending, 30), (OrderStatus.pending, 30),
        (OrderStatus.pending, 30), (OrderStatus.pending, 30), (OrderStatus.pending, 30),
        (OrderStatus.in_transit, 40), (OrderStatus.in_transit, 5), (OrderStatus.in_transit, 20),
        (OrderStatus.in_transit, 20), (OrderStatus.assigned, 15), (OrderStatus.delivered, 25),
    ]
    made = [_make_shipment(db_session, st, sec) for st, sec in plan]

    def fifo(status_filter=None):
        rows = [m for m in made if status_filter is None or m.status.value == status_filter]
        return [str(m.id) for m in sorted(rows, key=lambda m: (m.seconds, m.id))]

    admin, service = _bearer(tokens.admin), dict(KEY)
    _assert_ids(_list(client, admin), fifo())
    for status_value in SERVICE_ALLOWED:
        _assert_ids(_list(client, admin, f"status={status_value}"), fifo(status_value))
        _assert_ids(_list(client, service, f"status={status_value}"), fifo(status_value))


# ---------------------------------------------------------------------------
# Otras garantias
# ---------------------------------------------------------------------------
def test_database_error_while_validating_the_jwt_is_not_turned_into_401(client, db_session, world, tokens, monkeypatch):
    def broken_query(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("base de datos caida"))

    monkeypatch.setattr(db_session, "query", broken_query)

    with pytest.raises(OperationalError):
        _list(client, _bearer(tokens.admin))


# Generar /openapi.json avisa de «Duplicate Operation ID» porque app.main incluye shipments.router dos
# veces (preexistente desde el Sprint 1, ajeno a este bloque); se filtra aqui para no repetir el aviso.
@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_openapi_keeps_status_as_a_single_enum_parameter(client):
    schema = client.get("/openapi.json").json()
    params = schema["paths"]["/api/shipments"]["get"]["parameters"]
    [status_param] = [p for p in params if p["name"] == "status" and p["in"] == "query"]
    text = json.dumps(status_param["schema"])

    assert "array" not in text  # no es una lista: un unico valor del enum
    assert "OrderStatus" in text
    assert schema["components"]["schemas"]["OrderStatus"]["enum"] == FIVE_STATUSES  # el enum no cambia
