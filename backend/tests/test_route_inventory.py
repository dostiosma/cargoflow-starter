"""Bloque 2E-7: el inventario de rutas del codigo y el del Master Spec dicen lo mismo (secciones 7, 10.2 y 14).

Lee el CARGOFLOW_MASTER_SPEC.md real del repositorio (tests/route_contract.py) y comprueba, en los dos sentidos:

1. La tabla de la seccion 7 y la matriz de la seccion 10.2 listan exactamente las mismas operaciones, sin repetidos.
2. Toda ruta registrada en FastAPI esta documentada, y toda operacion documentada como implementada esta
   registrada. La unica excepcion es GET /api/reports/daily, que el spec debe declarar expresamente «no
   implementada» (y solo ella). /docs, /redoc y /openapi.json no son endpoints de negocio y no cuentan.
3. Ningun metodo y ruta esta registrado dos veces. Se comprueba sobre las rutas registradas, no sobre el dict
   `paths` de OpenAPI, que fundiria los duplicados.
4. Toda operacion protegida tiene una politica EXPLICITA en la matriz (cada identidad decidida) y la dependencia de
   identidad de la ruta es la que esa politica exige (humana, doble o de servicio, seccion 10.4); toda operacion
   publica no exige credencial. Cambiar la fila sin cambiar la ruta, o la ruta sin cambiar la fila, falla.
5. La tabla de las cuatro operaciones de servicio cuadra con la columna de servicio de la matriz.

No comprueba una lista de rutas escrita a mano: una operacion nueva en el codigo o en el spec que no se refleje en
el resto del contrato rompe estas pruebas. Las del bloque «la comprobacion detecta» lo demuestran alterando a
proposito el spec o las rutas registradas y exigiendo que cada categoria de problema salte.

Ademas fija GET /health, que el spec documenta desde este bloque como endpoint publico de infraestructura
(liveness): el Definition of Done exige al menos un test por cada endpoint de la seccion 7.
"""

import pytest
from fastapi import APIRouter, Depends, FastAPI
from route_contract import (
    KINDS,
    REPORTS_DAILY,
    SPEC_PATH,
    RegisteredRoute,
    collect_registered_routes,
    expected_identity,
    fmt,
    inventory_problems,
    parse_matrix,
    parse_section_7,
    parse_service_operations,
    service_contract_problems,
    service_kind,
)

from app import events as events_module
from app import n8n_client
from app.config import settings
from app.database import get_db
from app.deps import get_current_user, require_admin_identity
from app.main import app
from app.routers import shipments as shipments_module

SPEC = SPEC_PATH.read_text(encoding="utf-8")
REGISTERED = collect_registered_routes(app)

SERVICE_KEY = "clave-de-servicio-valida"


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"el spec no contiene exactamente una vez: {old!r}"
    return text.replace(old, new)


def _only(problems, kind):
    """Las pruebas reales exigen una categoria vacia y un fallo muestra sus problemas."""
    return problems[kind]


@pytest.fixture(scope="module")
def real_problems():
    return inventory_problems(SPEC, REGISTERED)


# ------------------------------------------------------------------ 1. el spec contra si mismo


def test_the_spec_tables_are_found_and_every_row_is_recognized():
    # El parseo falla en voz alta ante una fila que no reconoce; aqui se exige ademas que haya filas.
    assert parse_section_7(SPEC)
    assert parse_matrix(SPEC)
    assert parse_service_operations(SPEC)


def test_section_7_and_the_matrix_list_exactly_the_same_operations(real_problems):
    assert _only(real_problems, "spec_mismatch") == []
    assert {entry.operation for entry in parse_section_7(SPEC)} == {row.operation for row in parse_matrix(SPEC)}


def test_no_operation_is_documented_twice_in_the_spec(real_problems):
    assert _only(real_problems, "spec_duplicates") == []


def test_only_reports_daily_is_declared_not_implemented_in_the_spec(real_problems):
    assert _only(real_problems, "unimplemented") == []


def test_the_four_service_operations_agree_with_the_matrix(real_problems):
    assert _only(real_problems, "service_contract") == []


# ------------------------------------------------------------------ 2. el codigo contra el spec


def test_every_registered_operation_is_documented_in_the_spec(real_problems):
    assert _only(real_problems, "undocumented") == []


def test_every_documented_operation_is_registered_except_the_unimplemented_one(real_problems):
    assert _only(real_problems, "missing") == []
    registered = {route.operation for route in REGISTERED}
    assert REPORTS_DAILY not in registered  # su ausencia es intencional (spec secciones 3, 7 y 10.2)


def test_no_method_and_path_is_registered_twice(real_problems):
    assert _only(real_problems, "registered_duplicates") == []


def test_documentation_routes_are_not_counted_as_business_endpoints():
    paths = {route.path for route in REGISTERED}
    assert not {"/docs", "/redoc", "/openapi.json"} & paths
    # Y existen en la aplicacion: la exclusion es real y no una ausencia casual.
    application_paths = {getattr(route, "path", None) for route in app.routes}
    assert {"/docs", "/redoc", "/openapi.json"} <= application_paths


# ------------------------------------------------------------------ 3. politica explicita por operacion


def test_every_protected_operation_has_an_explicit_policy_that_its_identity_dependency_enforces(real_problems):
    assert _only(real_problems, "policy") == []
    matrix = {row.operation: row for row in parse_matrix(SPEC)}
    protected = [route for route in REGISTERED if route.operation in matrix and matrix[route.operation].public == "No"]
    assert protected  # el recorrido no es vacio
    for route in protected:
        assert route.identity == (expected_identity(matrix[route.operation]),), fmt(route.operation)


def test_public_operations_require_no_credential():
    matrix = {row.operation: row for row in parse_matrix(SPEC)}
    public_in_spec = {operation for operation, row in matrix.items() if row.public == "Sí"}
    public_in_code = {route.operation for route in REGISTERED if not route.identity}
    # Las publicas del spec son exactamente las rutas registradas que no exigen ninguna identidad.
    assert public_in_code == public_in_spec
    assert public_in_spec == {("POST", "/api/auth/login"), ("GET", "/health")}


def test_the_service_identity_is_limited_to_the_dual_and_service_routes():
    matrix = {row.operation: row for row in parse_matrix(SPEC)}
    by_class = {}
    for route in REGISTERED:
        by_class.setdefault(route.identity, set()).add(route.operation)
    granted = {operation for operation, row in matrix.items() if service_kind(row.service) in ("yes", "restricted")}
    in_code = by_class[("require_admin_or_service_identity",)] | by_class[("require_service_identity",)]
    assert in_code == granted  # tres rutas, cuatro operaciones (GET /api/shipments con dos estados)
    assert len(granted) == 3


# ------------------------------------------------------------------ 4. la comprobacion detecta


def _problems_with(spec=SPEC, registered=REGISTERED):
    return inventory_problems(spec, registered)


def test_the_check_detects_an_operation_added_only_to_section_7():
    spec = _replace_once(SPEC, "| POST | /api/auth/login |", "| GET | /api/nuevo | Operacion nueva | Nadie |\n| POST | /api/auth/login |")

    problems = _problems_with(spec)

    assert any("/api/nuevo" in text for text in problems["spec_mismatch"])
    assert any("/api/nuevo" in text for text in problems["missing"])  # documentada y sin implementar


def test_the_check_detects_an_operation_added_only_to_the_matrix():
    spec = _replace_once(SPEC, "| `POST /api/auth/login` | Sí | — | — | — |\n", "| `POST /api/auth/login` | Sí | — | — | — |\n| `DELETE /api/nuevo` | No | Sí | No | No |\n")

    problems = _problems_with(spec)

    assert any("DELETE /api/nuevo" in text for text in problems["spec_mismatch"])


def test_the_check_detects_an_operation_missing_from_one_table():
    spec = _replace_once(SPEC, "| `POST /api/auth/login` | Sí | — | — | — |\n", "")

    assert any("POST /api/auth/login" in text for text in _problems_with(spec)["spec_mismatch"])


def test_the_check_detects_a_registered_route_that_the_spec_does_not_document():
    spec = _replace_once(SPEC, "| `POST /api/auth/login` | Sí | — | — | — |\n", "")
    spec = _replace_once(spec, "| POST | /api/auth/login | Login, devuelve JWT | React, Flutter |\n", "")

    # Una ruta registrada (aqui el login) que ninguna de las dos tablas documenta.
    assert any("POST /api/auth/login" in text for text in _problems_with(spec)["undocumented"])


def test_the_check_detects_a_new_protected_route_without_a_policy():
    registered = [*REGISTERED, RegisteredRoute("GET", "/api/otra", ("get_current_user",))]

    assert any("/api/otra" in text for text in _problems_with(registered=registered)["undocumented"])


def test_the_check_detects_a_documented_operation_that_the_code_does_not_register():
    registered = [route for route in REGISTERED if route.operation != ("GET", "/api/vehicles")]

    assert any("GET /api/vehicles" in text for text in _problems_with(registered=registered)["missing"])


def test_the_check_detects_the_same_method_and_path_registered_twice():
    registered = [*REGISTERED, REGISTERED[0]]

    assert any(fmt(REGISTERED[0].operation) in text for text in _problems_with(registered=registered)["registered_duplicates"])


def _demo_application(include_times):
    application = FastAPI()
    router = APIRouter(prefix="/api/demo")

    @router.get("/{item_id}")
    def demo(item_id: str, user=Depends(get_current_user)):
        return {}

    for _ in range(include_times):
        application.include_router(router)
    return application


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID:UserWarning")
def test_the_collector_sees_a_router_included_twice_that_openapi_would_hide():
    twice = _demo_application(2)
    once = _demo_application(1)

    # OpenAPI muestra una sola operacion en los dos casos: su dict `paths` funde los duplicados.
    assert list(twice.openapi()["paths"]) == list(once.openapi()["paths"]) == ["/api/demo/{item_id}"]
    # El colector si los distingue, y la comprobacion lo informa como problema.
    assert [route.operation for route in collect_registered_routes(twice)] == [("GET", "/api/demo/{id}")] * 2
    assert [route.operation for route in collect_registered_routes(once)] == [("GET", "/api/demo/{id}")]
    assert _problems_with(registered=collect_registered_routes(twice))["registered_duplicates"]


def test_the_collector_sees_the_real_shipments_router_included_twice():
    application = FastAPI()
    application.include_router(shipments_module.router)
    application.include_router(shipments_module.router)

    problems = _problems_with(registered=collect_registered_routes(application))

    # Es el defecto que este bloque corrige en main.py: las cinco operaciones de shipments, dos veces.
    assert len(problems["registered_duplicates"]) == 5


def test_the_collector_ignores_routes_that_are_not_in_openapi():
    application = _demo_application(1)

    @application.get("/oculta", include_in_schema=False)
    def hidden():
        return {}

    assert [route.path for route in collect_registered_routes(application)] == ["/api/demo/{id}"]


def test_the_check_detects_a_policy_that_the_dependency_does_not_enforce():
    # La fila deja de ser solo admin (el driver pasa a «Sí») y la ruta sigue exigiendo require_admin_identity.
    spec = _replace_once(
        SPEC, "| `GET /api/vehicles` | No | Sí | No | No |", "| `GET /api/vehicles` | No | Sí | Sí | No |"
    )

    problems = _problems_with(spec)["policy"]

    assert any("GET /api/vehicles" in text and "get_current_user" in text for text in problems)


def test_the_check_detects_a_protected_route_that_lost_its_identity_dependency():
    registered = [
        RegisteredRoute(route.method, route.path, ()) if route.operation == ("GET", "/api/vehicles") else route
        for route in REGISTERED
    ]

    assert any("GET /api/vehicles" in text for text in _problems_with(registered=registered)["policy"])


def test_the_check_detects_a_service_permission_that_the_route_does_not_enforce():
    # La matriz dice que la identidad de servicio no puede asignar, pero la ruta sigue siendo doble.
    spec = _replace_once(
        SPEC, "| `POST /api/shipments/{id}/assign` | No | Sí | No | Sí |", "| `POST /api/shipments/{id}/assign` | No | Sí | No | No |"
    )

    problems = _problems_with(spec)

    assert any("POST /api/shipments/{id}/assign" in text for text in problems["policy"])
    assert any("POST /api/shipments/{id}/assign" in text for text in problems["service_contract"])


def test_the_check_detects_a_row_without_an_explicit_policy():
    spec = _replace_once(
        SPEC, "| `GET /api/vehicles` | No | Sí | No | No |", "| `GET /api/vehicles` | No | Sí |  | No |"
    )

    assert any("GET /api/vehicles" in text and "driver" in text for text in _problems_with(spec)["policy"])


def test_the_check_detects_a_public_route_that_the_spec_declares_protected():
    spec = _replace_once(SPEC, "| `POST /api/auth/login` | Sí | — | — | — |", "| `POST /api/auth/login` | No | Sí | No | No |")

    assert any("POST /api/auth/login" in text for text in _problems_with(spec)["policy"])


def test_the_check_detects_a_route_marked_not_implemented_by_mistake_or_to_excuse_it():
    spec = _replace_once(
        SPEC, "| GET | /api/vehicles | Listar vehículos;", "| GET | /api/vehicles | Ruta aún no implementada. Listar vehículos;"
    )

    problems = _problems_with(spec)

    assert problems["unimplemented"]
    assert any("GET /api/vehicles" in text for text in problems["undocumented"])  # registrada y «no implementada»


def test_the_check_detects_reports_daily_losing_its_not_implemented_mark():
    spec = _replace_once(SPEC, "Ruta aún no implementada.", "Ruta disponible.")

    problems = _problems_with(spec)

    assert problems["unimplemented"]
    assert any("GET /api/reports/daily" in text for text in problems["missing"])


def test_the_check_detects_a_service_table_that_disagrees_with_the_matrix():
    spec = _replace_once(SPEC, "| `PATCH /api/shipments/{id}/risk` | Sí (reservada a n8n) | WF2 |\n", "")

    assert any("risk" in text for text in _problems_with(spec)["service_contract"])


# --- La columna «Identidad de servicio» de la matriz frente a la tabla de las cuatro operaciones (comparacion exacta) ---

MATRIX_SHIPMENTS_RESTRICTION = "| Solo `status=pending` o `status=in_transit` |"
TABLE_PENDING_ROW = "| `GET /api/shipments?status=pending` | Sí | WF1 (Cron) |\n"
TABLE_IN_TRANSIT_ROW = "| `GET /api/shipments?status=in_transit` | Sí | WF2 |\n"
TABLE_ASSIGN_ROW = "| `POST /api/shipments/{id}/assign` | Sí | WF1 |\n"
FOUR_OPERATIONS_RULE = "el spec fija cuatro operaciones de servicio y la tabla tiene"


def _service_problems(spec):
    """Solo la comparacion de servicio, sobre las dos tablas de ESE texto del spec."""
    return service_contract_problems(parse_matrix(spec), parse_service_operations(spec))


def test_the_real_spec_has_the_same_service_operations_in_the_matrix_and_in_the_table():
    assert _service_problems(SPEC) == []


def test_the_check_detects_a_status_added_only_to_the_matrix_restriction():
    """Regresion de la auditoria: status=delivered solo en la matriz, con la tabla de servicio sin tocar."""
    spec = _replace_once(
        SPEC, MATRIX_SHIPMENTS_RESTRICTION, "| Solo `status=pending`, `status=in_transit` o `status=delivered` |"
    )
    # Solo cambia la matriz: la tabla de las cuatro operaciones es exactamente la del spec real.
    assert parse_service_operations(spec) == parse_service_operations(SPEC)
    assert parse_matrix(spec) != parse_matrix(SPEC)

    problems = _service_problems(spec)

    assert any(
        "GET /api/shipments?status=delivered" in text and "la matriz autoriza este valor" in text for text in problems
    )
    assert any("la matriz autoriza 5 operaciones" in text and "la tabla lista 4" in text for text in problems)
    # Y el inventario completo lo informa en su categoria.
    assert inventory_problems(spec, REGISTERED)["service_contract"] == problems


def test_the_check_detects_a_status_removed_from_the_matrix_restriction():
    spec = _replace_once(SPEC, MATRIX_SHIPMENTS_RESTRICTION, "| Solo `status=pending` |")

    problems = _service_problems(spec)

    # La tabla sigue listando in_transit y la matriz ya no lo autoriza.
    assert any(
        "GET /api/shipments?status=in_transit" in text and "figura en la tabla de servicio" in text for text in problems
    )
    assert any("la matriz no autoriza ese valor" in text for text in problems)


def test_the_check_detects_a_status_listed_only_in_the_service_table():
    spec = _replace_once(
        SPEC, TABLE_IN_TRANSIT_ROW, TABLE_IN_TRANSIT_ROW + "| `GET /api/shipments?status=assigned` | Sí | WF1 |\n"
    )

    problems = _service_problems(spec)

    assert any("GET /api/shipments?status=assigned" in text and "la matriz no autoriza ese valor" in text for text in problems)
    assert any(FOUR_OPERATIONS_RULE + " 5" in text for text in problems)


def test_the_check_detects_a_status_missing_from_the_service_table():
    spec = _replace_once(SPEC, TABLE_PENDING_ROW, "")

    problems = _service_problems(spec)

    assert any(
        "GET /api/shipments?status=pending" in text and "la tabla de servicio no lo lista" in text for text in problems
    )
    assert any(FOUR_OPERATIONS_RULE + " 3" in text for text in problems)
    assert any("la matriz autoriza 4 operaciones" in text and "la tabla lista 3" in text for text in problems)


def test_the_check_detects_an_unrestricted_permission_that_the_table_restricts_with_a_query():
    # La matriz da «Sí» a POST assign sin restriccion; la tabla lo lista con un query parameter.
    spec = _replace_once(SPEC, TABLE_ASSIGN_ROW, "| `POST /api/shipments/{id}/assign?status=pending` | Sí | WF1 |\n")

    problems = _service_problems(spec)

    assert any("POST /api/shipments/{id}/assign: la matriz le da permiso sin restriccion" in text for text in problems)
    assert any("assign?status=pending" in text and "la tabla la restringe con una query" in text for text in problems)


def test_the_check_detects_a_restricted_operation_listed_without_a_query():
    spec = _replace_once(SPEC, TABLE_PENDING_ROW, TABLE_PENDING_ROW + "| `GET /api/shipments` | Sí | WF1 |\n")

    assert any("la tabla la lista sin query" in text for text in _service_problems(spec))


@pytest.mark.parametrize(
    "extra_row, operation, matrix_value",
    [
        pytest.param("| `GET /api/vehicles` | Sí | WF9 |\n", "GET /api/vehicles", "No", id="marked_no"),
        pytest.param("| `PATCH /api/shipments/{id}/status` | Sí | WF9 |\n", "PATCH /api/shipments/{id}/status", "No", id="driver_route"),
        pytest.param("| `GET /health` | Sí | WF9 |\n", "GET /health", "—", id="marked_not_applicable"),
    ],
)
def test_the_check_detects_an_operation_in_the_service_table_that_the_matrix_denies_to_the_service(
    extra_row, operation, matrix_value
):
    spec = _replace_once(SPEC, TABLE_ASSIGN_ROW, TABLE_ASSIGN_ROW + extra_row)

    problems = _service_problems(spec)

    assert any(operation in text and f"«{matrix_value}»" in text for text in problems)


def test_the_check_detects_an_operation_in_the_service_table_that_the_matrix_does_not_have():
    spec = _replace_once(SPEC, TABLE_ASSIGN_ROW, TABLE_ASSIGN_ROW + "| `DELETE /api/shipments/{id}` | Sí | WF9 |\n")

    assert any("DELETE /api/shipments/{id}" in text and "la matriz no tiene esa operacion" in text for text in _service_problems(spec))


def test_the_check_detects_a_row_duplicated_in_the_service_table():
    spec = _replace_once(SPEC, TABLE_PENDING_ROW, TABLE_PENDING_ROW + TABLE_PENDING_ROW)

    problems = _service_problems(spec)

    assert any("GET /api/shipments?status=pending aparece 2 veces en la tabla de servicio" in text for text in problems)
    assert any(FOUR_OPERATIONS_RULE + " 5" in text for text in problems)


def test_the_check_detects_a_service_table_row_that_does_not_grant_permission():
    spec = _replace_once(SPEC, TABLE_PENDING_ROW, "| `GET /api/shipments?status=pending` | No | WF1 (Cron) |\n")

    assert any("el permiso de esta fila es «No»" in text for text in _service_problems(spec))


def test_the_check_detects_a_matrix_restriction_that_does_not_name_its_values():
    spec = _replace_once(SPEC, MATRIX_SHIPMENTS_RESTRICTION, "| Solo los estados pending e in_transit |")

    problems = _service_problems(spec)

    assert any("no se puede interpretar" in text for text in problems)
    # Y sin valores interpretables, la tabla queda sin respaldo en la matriz: tampoco pasa por el recuento.
    assert any("GET /api/shipments?status=pending" in text and "figura en la tabla de servicio" in text for text in problems)


def test_the_comparison_is_not_hard_coded_to_pending_and_in_transit():
    # Los dos valores cambian a la vez en la matriz y en la tabla: la comparacion sigue exacta y no protesta.
    spec = _replace_once(SPEC, MATRIX_SHIPMENTS_RESTRICTION, "| Solo `status=pending` o `status=assigned` |")
    spec = _replace_once(spec, TABLE_IN_TRANSIT_ROW, "| `GET /api/shipments?status=assigned` | Sí | WF2 |\n")

    assert _service_problems(spec) == []


def test_the_comparison_is_not_hard_coded_to_the_status_parameter():
    spec = _replace_once(SPEC, MATRIX_SHIPMENTS_RESTRICTION, "| Solo `priority=high` o `priority=normal` |")
    spec = _replace_once(spec, TABLE_PENDING_ROW, "| `GET /api/shipments?priority=high` | Sí | WF1 (Cron) |\n")
    spec = _replace_once(spec, TABLE_IN_TRANSIT_ROW, "| `GET /api/shipments?priority=normal` | Sí | WF2 |\n")

    assert _service_problems(spec) == []


def test_a_fifth_operation_added_to_both_tables_only_breaks_the_four_operations_rule():
    # Matriz y tabla coinciden exactamente (cinco y cinco): lo unico que salta es que el spec fija cuatro.
    spec = _replace_once(
        SPEC, MATRIX_SHIPMENTS_RESTRICTION, "| Solo `status=pending`, `status=in_transit` o `status=assigned` |"
    )
    spec = _replace_once(
        spec, TABLE_IN_TRANSIT_ROW, TABLE_IN_TRANSIT_ROW + "| `GET /api/shipments?status=assigned` | Sí | WF1 |\n"
    )

    assert _service_problems(spec) == [FOUR_OPERATIONS_RULE + " 5"]


def test_every_category_of_problem_is_exercised_by_these_checks():
    # Si se anade una categoria a inventory_problems, hay que decidir como se demuestra que detecta algo.
    assert set(KINDS) == {
        "spec_duplicates",
        "spec_mismatch",
        "unimplemented",
        "undocumented",
        "missing",
        "registered_duplicates",
        "policy",
        "service_contract",
    }


def test_the_check_detects_an_operation_documented_twice_in_the_spec():
    spec = _replace_once(SPEC, "| `POST /api/auth/login` | Sí | — | — | — |\n", "| `POST /api/auth/login` | Sí | — | — | — |\n| `POST /api/auth/login` | Sí | — | — | — |\n")

    assert any("POST /api/auth/login" in text for text in _problems_with(spec)["spec_duplicates"])


def test_require_admin_identity_is_the_identity_of_every_admin_only_route():
    # Una verificacion directa de que la traduccion de la matriz no es circular: el nombre mapeado es el real.
    matrix = {row.operation: row for row in parse_matrix(SPEC)}
    admin_only = [operation for operation, row in matrix.items() if (row.admin, row.driver, row.service) == ("Sí", "No", "No")]
    assert len(admin_only) == 7  # las siete operaciones restringidas a admin de la seccion 10.2
    for route in REGISTERED:
        if route.operation in admin_only:
            assert route.identity == (require_admin_identity.__name__,)


# ------------------------------------------------------------------ 5. GET /health (publico de infraestructura)

CREDENTIAL_HEADERS = [
    pytest.param({}, id="no_credentials"),
    pytest.param({"Authorization": "Bearer esto-no-es-un-jwt"}, id="invalid_jwt"),
    pytest.param({"Authorization": "Basic dXNlcjpwYXNz"}, id="basic_scheme"),
    pytest.param({"Authorization": ""}, id="empty_authorization"),
    pytest.param({"X-N8N-API-Key": SERVICE_KEY}, id="valid_api_key"),
    pytest.param({"X-N8N-API-Key": "clave-incorrecta"}, id="wrong_api_key"),
    pytest.param({"X-N8N-API-Key": ""}, id="empty_api_key"),
    pytest.param({"Authorization": "Bearer esto-no-es-un-jwt", "X-N8N-API-Key": SERVICE_KEY}, id="jwt_and_api_key"),
]


def test_health_answers_200_with_the_documented_body(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize("configured_key", [SERVICE_KEY, ""], ids=["configured", "not_configured"])
@pytest.mark.parametrize("headers", CREDENTIAL_HEADERS)
def test_health_is_public_and_ignores_every_credential(client, monkeypatch, headers, configured_key):
    monkeypatch.setattr(settings, "n8n_api_key", configured_key)

    response = client.get("/health", headers=headers)

    # Publica: ninguna credencial, valida o no, cambia el resultado; nunca 401, 403 ni 503 (tampoco la peticion
    # ambigua de JWT y API key a la vez, ni con N8N_API_KEY sin configurar).
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_does_not_depend_on_the_database_redis_or_n8n(client, monkeypatch):
    def broken_database():
        raise AssertionError("/health no debe abrir una sesion de base de datos")
        yield  # pragma: no cover

    def forbidden(*args, **kwargs):
        raise AssertionError("/health no debe llamar a Redis ni a n8n")

    app.dependency_overrides[get_db] = broken_database
    monkeypatch.setattr(events_module.redis, "from_url", forbidden)
    monkeypatch.setattr(n8n_client.httpx2, "post", forbidden)

    response = client.get("/health")

    # Liveness: responde aunque la base de datos, Redis o n8n no esten disponibles.
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
