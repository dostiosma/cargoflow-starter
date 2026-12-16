"""T3-L -- el recorrido PostgreSQL -> ORM -> FastAPI -> HTTP devuelve las fechas como UTC con sufijo `Z`.

Contrato: master spec, secciones 6, 7 y 14 (serializacion UTC explicita). La seccion 14 exige al
menos una prueba REAL de este recorrido; las pruebas SQLite (tests/test_utc_serialization.py)
cubren el contrato de los esquemas y de las rutas, pero no lo que PostgreSQL entrega al ORM.

Lo que se prueba, contra el PostgreSQL desechable del harness (sin tocar ninguna otra base):

  * Fechas de Shipment (`timestamp without time zone`): se escriben con los endpoints reales
    (assign -> in_transit -> delivered, reloj determinista en los modulos que generan la fecha, con
    zona distinta de UTC), se leen por SQL directo (`timestamp::text`, que no depende de ninguna
    zona de sesion) y por la API (GET detalle, PATCH status, PATCH risk, listado y ruta del
    conductor). Cada texto de la API debe ser el instante guardado, en UTC, con sufijo `Z` y los seis
    digitos de microsegundos. Escritura y lectura se hacen con sesiones en UTC y en America/Bogota
    (las cuatro combinaciones): ni la zona de la sesion ni el formato de la serializacion deben
    alterar el instante.
  * `orders.created_at` (lo genera PostgreSQL con `clock_timestamp()` en UTC): POST /api/orders,
    GET /api/orders, GET /api/orders/{id} y PATCH /api/orders/{id}/status devuelven el mismo texto
    con `Z`, igual al valor guardado, con la sesion en UTC y en America/Bogota.
  * UserOut: ninguna ruta lo usa; se valida a nivel de esquema con un User leido de PostgreSQL por el
    ORM (`from_attributes`), bajo ambas zonas.

Como leer un fallo (mismas convenciones que T3-K):
  [CF-INFRA:*]   montaje o aislamiento de la prueba. No es un defecto de produccion.
  [CF-LEAK]      sesiones o hilos sin cerrar (lo informa harness.verify_clean()).
  [CF-DETECT:API_TEXT_NOT_UTC_Z_CONTRACT]
                 la API devolvio un texto que no es `AAAA-MM-DDThh:mm:ss[.ffffff]Z`.
  [CF-DETECT:API_VALUE_DIFFERS_FROM_STORED_VALUE]
                 la API, interpretada como UTC, no es el valor que guarda la base.
  [CF-DETECT:API_VALUE_DIFFERS_FROM_UTC_CONTRACT]
                 la API no da el instante UTC esperado (fechas con reloj determinista), devuelve
                 null donde se esperaba una fecha o una fecha donde se esperaba null.
  [CF-DETECT:API_TEXT_DIFFERS_BETWEEN_ENDPOINTS]
                 el mismo valor se serializa con texto distinto segun el endpoint.
  Una excepcion con Traceback (sin [CF-...]) es un error de la propia prueba.

Sin xfail ni tolerancias: cualquier diferencia es un fallo. Cada prueba imprime una tabla de
evidencia (esperado, almacenado, API); con `-rA` se ve tambien en las pruebas que pasan.
"""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import app.routers.shipments as shipments_module
import app.shipment_lifecycle as lifecycle_module
from app import operating_day
from app.config import settings
from app.main import app as fastapi_app
from app.models import User
from app.schemas import UserOut

from .harness import detect_fail, infra_fail
from .test_t3k_session_timezone import (  # reutiliza el montaje ya revisado de T3-K, sin duplicarlo
    MINUS_5, WRITE_READ, ZONE_LABEL, ZONES, call, fixed_datetime, read_row, require_timestamp_columns,
    zone_lab,  # noqa: F401 - es una fixture: pytest la resuelve por nombre en este modulo
)

pytestmark = pytest.mark.pg_concurrency

# Instantes deterministas (UTC). Microsegundos con ceros a la derecha para que cualquier recorte
# del texto (".12" en vez de ".120000") se vea.
ASSIGN_AT = datetime(2026, 1, 15, 15, 0, 0, 120000, tzinfo=timezone.utc)
DELIVER_AT = datetime(2026, 1, 15, 18, 30, 0, 654321, tzinfo=timezone.utc)
ASSIGN_TEXT = "2026-01-15T15:00:00.120000Z"
ETA_TEXT = "2026-01-15T19:00:00.120000Z"          # D6: assigned_at + 4 h
DELIVER_TEXT = "2026-01-15T18:30:00.654321Z"

UTC_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{6})?Z$")

TEXT_CODE = "API_TEXT_NOT_UTC_Z_CONTRACT"
STORED_CODE = "API_VALUE_DIFFERS_FROM_STORED_VALUE"
CONTRACT_CODE = "API_VALUE_DIFFERS_FROM_UTC_CONTRACT"
ENDPOINTS_CODE = "API_TEXT_DIFFERS_BETWEEN_ENDPOINTS"
CODE_PRIORITY = (TEXT_CODE, STORED_CODE, CONTRACT_CODE, ENDPOINTS_CODE)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def stored_instant(text):
    """`timestamp::text` de PostgreSQL (UTC sin zona, p. ej. '2026-01-15 15:00:00.12') -> UTC con zona."""
    if text is None:
        return None
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def api_instant(text):
    return None if text is None else datetime.fromisoformat(text.replace("Z", "+00:00"))


class Evidence:
    """Acumula discrepancias y lineas de evidencia; un unico fallo con todo al final."""

    def __init__(self, context):
        self.context = context
        self.lines = []
        self.problems = []

    def check(self, label, text, *, stored=None, expected=None, expected_text=None, expected_null=False):
        """Compara un texto de fecha de la API con lo esperado, comprobando null en AMBOS sentidos.

        `expected_null=True`: el contrato exige JSON null (p. ej. actual_delivery antes de la entrega)
        y cualquier valor no nulo es un fallo. Es incompatible con stored/expected/expected_text.
        `expected_null=False` (por defecto): se espera una fecha UTC con `Z` y recibir null es un fallo.
        """
        if expected_null and (stored is not None or expected is not None or expected_text is not None):
            raise ValueError(f"{label}: expected_null=True no admite stored, expected ni expected_text")
        shown = "null" if expected_null else repr(expected_text or expected)
        self.lines.append(f"[T3-L] {self.context} {label}: api={text!r} almacenado={stored!r} esperado={shown}")
        if expected_null:
            if text is not None:
                self.problems.append((CONTRACT_CODE, f"{label}: la API devuelve {text!r} y se esperaba null"))
            return
        if text is None:
            self.problems.append((CONTRACT_CODE, f"{label}: la API devuelve null y se esperaba un valor"))
            return
        if not UTC_TEXT.match(text):
            self.problems.append((TEXT_CODE, f"{label}: {text!r} no es AAAA-MM-DDThh:mm:ss[.ffffff]Z"))
            return
        instant = api_instant(text)
        if stored is not None and instant != stored:
            self.problems.append((STORED_CODE, f"{label}: la API devuelve {text} y la base guarda {stored.isoformat()}"))
        if expected is not None and instant != expected:
            self.problems.append((CONTRACT_CODE, f"{label}: la API devuelve {text} y se esperaba {expected.isoformat()}"))
        if expected_text is not None and text != expected_text:
            self.problems.append((CONTRACT_CODE, f"{label}: el texto es {text!r} y se esperaba {expected_text!r}"))

    def same(self, label, *texts):
        self.lines.append(f"[T3-L] {self.context} {label}: {list(texts)}")
        if len(set(texts)) != 1:
            self.problems.append((ENDPOINTS_CODE, f"{label}: {list(texts)}"))

    def finish(self):
        print("\n".join(self.lines))
        if not self.problems:
            return
        primary = min((code for code, _ in self.problems), key=CODE_PRIORITY.index)
        body = "\n".join(f"  - [{code}] {text}" for code, text in self.problems)
        detect_fail(primary, f"{self.context}: {len(self.problems)} discrepancia(s)\n{body}")


def api_item(rows, shipment_id, where):
    found = next((row for row in rows if row["id"] == str(shipment_id)), None)
    if found is None:
        infra_fail("SHIPMENT_NOT_IN_API_LIST", f"{where} no incluye {shipment_id}")
    return found


# ---------------------------------------------------------------------------
# Fechas de Shipment: assign -> in_transit -> risk -> delivered, lectura por todas las rutas
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("write_zone,read_zone", WRITE_READ)
def test_t3l_shipment_dates_postgres_to_http_with_z(harness, zone_lab, monkeypatch, write_zone, read_zone):
    """Escribe con sesiones en `write_zone` y lee por la API con sesiones en `read_zone`."""
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    shipment_id, driver_id = seeded.shipment_ids[0], seeded.driver_ids[0]
    tag = f"{ZONE_LABEL[write_zone]}-{ZONE_LABEL[read_zone]}"
    context = f"escritura={write_zone} lectura={read_zone}"
    require_timestamp_columns(h.pg, "shipments", ("assigned_at", "estimated_delivery", "actual_delivery"))
    evidence = Evidence(context)
    url = f"/api/shipments/{shipment_id}"
    # PATCH /risk es de la identidad de servicio de n8n (spec, seccion 10): se le da una credencial
    # de prueba a la configuracion en memoria (monkeypatch); no se toca ninguna variable ni archivo.
    monkeypatch.setattr(settings, "n8n_api_key", "t3l-service-key")

    # --- escritura: reloj determinista (zona distinta de UTC) en los modulos que generan las fechas
    with monkeypatch.context() as patch:
        patch.setattr(shipments_module, "datetime", fixed_datetime(ASSIGN_AT, as_tzinfo=MINUS_5))
        patch.setattr(lifecycle_module, "datetime", fixed_datetime(DELIVER_AT, as_tzinfo=MINUS_5))
        with zone_lab.use(write_zone):
            assigned = call(h, f"assign-{tag}", "POST", f"{url}/assign")
            if assigned.created is not True:
                infra_fail("FLOW_STEP_REJECTED", f"assign no creo la asignacion: {assigned.describe()}")
            zone_lab.require_zone_applied(write_zone)

        # --- lecturas con la asignacion hecha (assigned): detalle, listado y ruta del conductor
        with zone_lab.use(read_zone):
            detail_assigned = call(h, f"detail-assigned-{tag}", "GET", url).body
            list_assigned = call(h, f"list-assigned-{tag}", "GET", "/api/shipments?status=assigned").body
            route = call(h, f"route-{tag}", "GET", f"/api/drivers/{driver_id}/shipments").body
            zone_lab.require_zone_applied(read_zone)

        with zone_lab.use(write_zone):
            in_transit = call(h, f"transit-{tag}", "PATCH", f"{url}/status", {"status": "in_transit"}).body

        with zone_lab.use(write_zone):
            # PATCH /risk: solo la credencial de servicio (X-N8N-API-Key), sin JWT. start_request del
            # arnes siempre envia el JWT de admin, que aqui daria 403, asi que esta peticion se hace de
            # forma sincrona con un cliente propio: usa el mismo get_db del arnes (una sesion por
            # peticion, con la zona de escritura) y su sesion queda cerrada al volver.
            with TestClient(fastapi_app) as client:
                risk_response = client.patch(
                    f"{url}/risk", json={"delay_risk_score": 0.5}, headers={"X-N8N-API-Key": "t3l-service-key"},
                )
            if risk_response.status_code != 200:
                infra_fail(
                    "FLOW_STEP_REJECTED", f"PATCH {url}/risk: {risk_response.status_code} {risk_response.text}",
                )
            risk = risk_response.json()
            deliver = call(h, f"deliver-{tag}", "PATCH", f"{url}/status", {"status": "delivered"}).body

    # --- almacenado: SQL directo; `timestamp::text` no depende de la zona de ninguna sesion
    row = read_row(
        h.pg,
        "SELECT assigned_at::text AS assigned_at, estimated_delivery::text AS estimated_delivery, "
        "actual_delivery::text AS actual_delivery FROM shipments WHERE id = :id",
        id=str(shipment_id),
    )
    stored = {column: stored_instant(row[column]) for column in ("assigned_at", "estimated_delivery", "actual_delivery")}

    # --- lecturas finales (delivered) con sesiones en la zona de lectura. La ruta del conductor incluye
    # un entregado solo si actual_delivery cae en el dia operativo en curso: se fija un reloj (en el
    # mismo dia operativo que la entrega) para que el envio entregado aparezca en ella.
    monkeypatch.setattr(operating_day, "utc_now", lambda: DELIVER_AT + timedelta(hours=1))
    with zone_lab.use(read_zone):
        detail_delivered = call(h, f"detail-delivered-{tag}", "GET", url).body
        list_delivered = call(h, f"list-delivered-{tag}", "GET", "/api/shipments?status=delivered").body
        route_delivered = call(h, f"route-delivered-{tag}", "GET", f"/api/drivers/{driver_id}/shipments").body
        zone_lab.require_zone_applied(read_zone)

    # El instante esperado de cada columna (contrato), independiente de lo que devuelva la API
    assigned_utc, eta_utc, deliver_utc = ASSIGN_AT, ASSIGN_AT + timedelta(hours=4), DELIVER_AT
    evidence.lines.append(
        f"[T3-L] {context} almacenado: assigned_at={row['assigned_at']} estimated_delivery={row['estimated_delivery']} "
        f"actual_delivery={row['actual_delivery']}"
    )
    # almacenado == contrato (T3-K ya lo exige; aqui solo se confirma la premisa de esta prueba)
    for column, expected in (("assigned_at", assigned_utc), ("estimated_delivery", eta_utc), ("actual_delivery", deliver_utc)):
        if stored[column] != expected:
            infra_fail(
                "STORED_VALUE_PREMISE_BROKEN",
                f"{column}: la base guarda {row[column]} y esta prueba parte de {expected.isoformat()} (ver T3-K)",
            )

    # ShipmentOut en asignado: estimated_delivery con Z, actual_delivery null
    evidence.check("GET detalle (assigned) estimated_delivery", detail_assigned["estimated_delivery"],
                   stored=stored["estimated_delivery"], expected=eta_utc, expected_text=ETA_TEXT)
    evidence.check("GET detalle (assigned) actual_delivery", detail_assigned["actual_delivery"], expected_null=True)
    # ShipmentListOut: las tres fechas
    item = api_item(list_assigned, shipment_id, "GET /api/shipments?status=assigned")
    evidence.check("GET listado assigned_at", item["assigned_at"], stored=stored["assigned_at"],
                   expected=assigned_utc, expected_text=ASSIGN_TEXT)
    evidence.check("GET listado estimated_delivery", item["estimated_delivery"], stored=stored["estimated_delivery"],
                   expected=eta_utc, expected_text=ETA_TEXT)
    evidence.check("GET listado actual_delivery (assigned)", item["actual_delivery"], expected_null=True)
    # DriverRouteShipmentOut: las tres fechas
    route_item = api_item(route, shipment_id, f"GET /api/drivers/{driver_id}/shipments")
    evidence.check("GET ruta assigned_at", route_item["assigned_at"], stored=stored["assigned_at"],
                   expected=assigned_utc, expected_text=ASSIGN_TEXT)
    evidence.check("GET ruta estimated_delivery", route_item["estimated_delivery"], stored=stored["estimated_delivery"],
                   expected=eta_utc, expected_text=ETA_TEXT)
    evidence.check("GET ruta actual_delivery (assigned)", route_item["actual_delivery"], expected_null=True)
    # PATCH status y PATCH risk (ShipmentOut)
    evidence.check("PATCH status in_transit estimated_delivery", in_transit["estimated_delivery"],
                   stored=stored["estimated_delivery"], expected=eta_utc, expected_text=ETA_TEXT)
    evidence.check("PATCH risk estimated_delivery", risk["estimated_delivery"], stored=stored["estimated_delivery"],
                   expected=eta_utc, expected_text=ETA_TEXT)
    evidence.check("PATCH risk actual_delivery", risk["actual_delivery"], expected_null=True)
    # Entregado: actual_delivery en ShipmentOut (PATCH y GET), listado y ruta
    evidence.check("PATCH status delivered actual_delivery", deliver["actual_delivery"],
                   stored=stored["actual_delivery"], expected=deliver_utc, expected_text=DELIVER_TEXT)
    evidence.check("GET detalle (delivered) actual_delivery", detail_delivered["actual_delivery"],
                   stored=stored["actual_delivery"], expected=deliver_utc, expected_text=DELIVER_TEXT)
    delivered_item = api_item(list_delivered, shipment_id, "GET /api/shipments?status=delivered")
    evidence.check("GET listado actual_delivery (delivered)", delivered_item["actual_delivery"],
                   stored=stored["actual_delivery"], expected=deliver_utc, expected_text=DELIVER_TEXT)
    route_done = api_item(route_delivered, shipment_id, f"GET /api/drivers/{driver_id}/shipments (delivered)")
    evidence.check("GET ruta actual_delivery (delivered)", route_done["actual_delivery"],
                   stored=stored["actual_delivery"], expected=deliver_utc, expected_text=DELIVER_TEXT)
    evidence.same(
        "mismo valor en ShipmentOut, ShipmentListOut y DriverRouteShipmentOut (actual_delivery)",
        deliver["actual_delivery"], delivered_item["actual_delivery"], route_done["actual_delivery"],
    )

    zone_lab.close()
    h.verify_clean()
    evidence.finish()


# ---------------------------------------------------------------------------
# orders.created_at: lo genera PostgreSQL (clock_timestamp() en UTC)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("zone", ZONES)
def test_t3l_order_created_at_postgres_to_http_with_z(harness, zone_lab, zone):
    h = harness
    h.seed(shipments=0, vehicles=0, drivers=0)
    require_timestamp_columns(h.pg, "orders", ("created_at",))
    tag = ZONE_LABEL[zone]
    context = f"zona={zone}"
    evidence = Evidence(context)

    with zone_lab.use(zone):
        created = call(
            h, f"create-{tag}", "POST", "/api/orders",
            {"customer_name": "Cliente T3-L", "origin_address": "A", "destination_address": "B"}, expect=201,
        ).body
        order_id = created["id"]
        listing = call(h, f"list-{tag}", "GET", "/api/orders").body
        detail = call(h, f"detail-{tag}", "GET", f"/api/orders/{order_id}").body
        cancelled = call(h, f"cancel-{tag}", "PATCH", f"/api/orders/{order_id}/status", {"status": "cancelled"}).body
        zone_lab.require_zone_applied(zone)

    row = read_row(h.pg, "SELECT created_at::text AS created_at FROM orders WHERE id = :id", id=order_id)
    stored = stored_instant(row["created_at"])
    evidence.lines.append(f"[T3-L] {context} almacenado: created_at={row['created_at']}")
    listed = next((entry for entry in listing if entry["id"] == order_id), None)
    if listed is None:
        infra_fail("ORDER_NOT_IN_API_LIST", f"GET /api/orders no incluye {order_id}")

    for label, text in (
        ("POST /api/orders", created["created_at"]),
        ("GET /api/orders", listed["created_at"]),
        ("GET /api/orders/{id}", detail["created_at"]),
        ("PATCH /api/orders/{id}/status", cancelled["created_at"]),
    ):
        evidence.check(f"{label} created_at", text, stored=stored)
        # con fraccion distinta de cero, la API muestra los seis digitos (no el recorte de PostgreSQL)
        if stored.microsecond and text is not None and not re.search(r"\.\d{6}Z$", text):
            evidence.problems.append((TEXT_CODE, f"{label}: faltan digitos de microsegundos en {text!r}"))
    evidence.same(
        "mismo texto en los cuatro endpoints de OrderOut",
        created["created_at"], listed["created_at"], detail["created_at"], cancelled["created_at"],
    )

    zone_lab.close()
    h.verify_clean()
    evidence.finish()


# ---------------------------------------------------------------------------
# UserOut: sin ruta; esquema + ORM leido de PostgreSQL
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("zone", ZONES)
def test_t3l_user_out_from_a_user_read_by_the_orm_from_postgres(harness, zone_lab, zone):
    h = harness
    h.seed(shipments=0, vehicles=0, drivers=1)   # crea un User admin y un User conductor con created_at explicito
    require_timestamp_columns(h.pg, "users", ("created_at",))
    context = f"zona={zone}"
    evidence = Evidence(context)

    with Session(zone_lab.engine(zone)) as session:
        shown = session.execute(sa.text("SHOW TimeZone")).scalar_one()
        if shown != zone:
            infra_fail("SESSION_ZONE_NOT_APPLIED", f"se pidio TimeZone={zone} y la sesion informa {shown!r}")
        users = session.query(User).order_by(User.email).all()
        outputs = [(user.email, UserOut.model_validate(user).model_dump_json()) for user in users]
    zone_lab.require_zone_applied(zone)

    if len(outputs) < 2:
        infra_fail("SEED_USERS_MISSING", f"se esperaban al menos 2 usuarios sembrados y hay {len(outputs)}")
    for email, text in outputs:
        row = read_row(h.pg, "SELECT created_at::text AS created_at FROM users WHERE email = :email", email=email)
        evidence.check(f"UserOut({email}) created_at", json.loads(text)["created_at"], stored=stored_instant(row["created_at"]))

    zone_lab.close()
    h.verify_clean()
    evidence.finish()
