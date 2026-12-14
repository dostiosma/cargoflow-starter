"""T3-K -- la zona horaria de la sesion de PostgreSQL y las fechas que persiste la aplicacion.

Pregunta: las columnas de fecha son `timestamp without time zone`, pero la aplicacion escribe
varias como `datetime` CON zona (aware, UTC): shipments.assigned_at / estimated_delivery /
actual_delivery y los defaults de created_at de users, vehicles y drivers. psycopg2 envia un
datetime con zona como literal `timestamptz`; PostgreSQL lo convierte a `timestamp` con la zona
de la SESION. Con sesion en UTC no cambia nada; con `America/Bogota` (UTC-5) el valor guardado
podria desplazarse. El contrato (spec, seccion 6, «Convencion temporal») exige UTC sin zona y que
la normalizacion no dependa de la zona de la sesion. Esta suite comprueba si es asi.

Dos niveles, para no confundir la base de datos con el codigo:
  * Sonda (nivel 1): tabla TEMP creada, rellenada y leida en UNA sola conexion, con la zona de la
    sesion confirmada por SHOW TimeZone en esa misma conexion. Caracteriza a PostgreSQL con el
    adaptador real de psycopg2; no usa codigo de la aplicacion. PASA si PostgreSQL se comporta
    como predice la hipotesis (el literal con zona se guarda en hora local de la sesion; el literal
    sin zona no cambia).
  * Aplicacion (nivel 2): los endpoints reales y los defaults del modelo, escribiendo bajo una zona
    y leyendo por la API bajo otra. FALLA si el valor guardado o devuelto no es el UTC del contrato.

Todo lo que escribe la aplicacion usa un reloj determinista (monkeypatch del `datetime` del modulo
que lo genera), asi que el valor esperado se conoce exactamente. No se sustituyen defaults por
valores explicitos ni se relaja ninguna comparacion.

Como leer un fallo:
  [CF-INFRA:*]   montaje o aislamiento de la prueba (zona no aplicada, sin permiso TEMP, paso del
                 flujo rechazado...). No es un defecto de produccion.
  [CF-LEAK]      sesiones o hilos sin cerrar (lo informa harness.verify_clean()). No es un defecto
                 de produccion; invalida el resultado.
  [CF-DETECT:PROBE_*]
                 PostgreSQL NO se comporta como predice la hipotesis (nivel 1).
  [CF-DETECT:STORED_VALUE_DIFFERS_FROM_UTC_CONTRACT]
                 defecto reproducido: lo guardado (SQL directo) no es el UTC esperado.
  [CF-DETECT:API_VALUE_DIFFERS_FROM_STORED_VALUE]
                 la API devuelve algo distinto de lo guardado.
  [CF-DETECT:API_VALUE_DIFFERS_FROM_UTC_CONTRACT]
                 la API, interpretada como UTC, no da el instante esperado.
  [CF-DETECT:ORDERS_CREATED_AT_OUTSIDE_DB_UTC_CLOCK_WINDOW]
                 el control de orders.created_at (ya naive explicito) no coincide con el reloj UTC.
  Una excepcion con Traceback (sin [CF-...]) es un error de la propia prueba.

Ampliacion (UtcDateTime): ademas de instantes UTC, se prueban valores aware con zona DISTINTA de
UTC (-05:00), que el spec exige convertir a UTC antes de guardar: a traves del codigo real de la
aplicacion (el reloj devuelve un aware -05:00) y escritos directamente con el ORM en las siete
columnas, bajo sesiones UTC y America/Bogota.

No hay xfail ni tolerancias: cualquier diferencia, incluida una de cinco horas, es un fallo.
Cada prueba imprime una tabla de evidencia (esperado, almacenado, API, diferencia); con `-rA` se
ve tambien en las pruebas que pasan.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import uuid

import pytest
import sqlalchemy as sa
from psycopg2.extensions import adapt
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

import app.models as models_module
import app.routers.shipments as shipments_module
import app.shipment_lifecycle as lifecycle_module
from app.models import (
    Driver, DriverStatus, Order, OrderPriority, OrderStatus, Shipment, User, UserRole, Vehicle,
    VehicleStatus, VehicleType,
)

from .harness import APP_NAME, InstrumentedSession, detect_fail, infra_fail

pytestmark = pytest.mark.pg_concurrency

UTC_ZONE = "UTC"
BOGOTA_ZONE = "America/Bogota"
MINUS_5 = timezone(timedelta(hours=-5), "COT")   # offset fijo -05:00: un aware con zona distinta de UTC
ZONE_LABEL = {UTC_ZONE: "UTC", BOGOTA_ZONE: "Bogota"}

# Instantes deterministas (UTC con zona). Microsegundos distintos de cero para que cualquier
# truncamiento tambien se vea.
PROBE_AT = datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=timezone.utc)
ASSIGN_AT = datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=timezone.utc)
DELIVER_AT = datetime(2026, 1, 15, 18, 30, 0, 654321, tzinfo=timezone.utc)
DEFAULTS_AT = datetime(2026, 1, 15, 12, 0, 0, 246810, tzinfo=timezone.utc)

ZONES = (pytest.param(UTC_ZONE, id="UTC"), pytest.param(BOGOTA_ZONE, id="Bogota"))
WRITE_READ = tuple(
    pytest.param(write, read, id=f"write-{ZONE_LABEL[write]}-read-{ZONE_LABEL[read]}")
    for write in (UTC_ZONE, BOGOTA_ZONE)
    for read in (UTC_ZONE, BOGOTA_ZONE)
)

STORED_CODE = "STORED_VALUE_DIFFERS_FROM_UTC_CONTRACT"
API_VS_STORED_CODE = "API_VALUE_DIFFERS_FROM_STORED_VALUE"
API_VS_CONTRACT_CODE = "API_VALUE_DIFFERS_FROM_UTC_CONTRACT"
ORDERS_CLOCK_CODE = "ORDERS_CREATED_AT_OUTSIDE_DB_UTC_CLOCK_WINDOW"
PROBE_AWARE_CODE = "PROBE_AWARE_LITERAL_NOT_STORED_AS_SESSION_LOCAL_TIME"
PROBE_NAIVE_CODE = "PROBE_NAIVE_LITERAL_ALTERED"
# Con varias discrepancias, el codigo del fallo es el mas basico (lo guardado antes que lo devuelto).
CODE_PRIORITY = (
    PROBE_AWARE_CODE,
    PROBE_NAIVE_CODE,
    STORED_CODE,
    API_VS_STORED_CODE,
    API_VS_CONTRACT_CODE,
    ORDERS_CLOCK_CODE,
)

TIMESTAMP_TYPE = "timestamp without time zone"


# ---------------------------------------------------------------------------
# Utilidades puras (sin base de datos)
# ---------------------------------------------------------------------------
def fixed_datetime(instant, as_tzinfo=None):
    """Subclase de datetime cuyo now() devuelve siempre `instant` (aware UTC). Con `as_tzinfo`,
    now() devuelve ese mismo instante expresado en esa zona SIN importar la que se le pida: asi se
    emula un reloj que produce valores aware con zona distinta de UTC."""

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            if as_tzinfo is not None:
                return instant.astimezone(as_tzinfo)
            return instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)

    return FixedDatetime


def utc_naive(instant):
    return instant.astimezone(timezone.utc).replace(tzinfo=None)


def zone_local_naive(instant, zone):
    return instant.astimezone(ZoneInfo(zone)).replace(tzinfo=None)


def parse_iso(text):
    """Texto de fecha (PostgreSQL o API) -> datetime naive en UTC. Una fecha con designador de
    zona se convierte a UTC; sin designador se interpreta como UTC (spec, seccion 6)."""
    if text is None:
        return None
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def fmt(value):
    return "None" if value is None else value.isoformat(sep=" ", timespec="microseconds")


def signed(delta):
    if delta is None:
        return "n/a"
    return f"{'-' if delta < timedelta(0) else '+'}{abs(delta)}"


@dataclass(frozen=True)
class Cell:
    label: str          # p. ej. "shipments.assigned_at"
    expected: object    # naive UTC del contrato
    stored: object      # naive leido por SQL directo
    api: object = None  # naive UTC devuelto por la API
    has_api: bool = False


def evaluate(context, cells):
    """Compara cada celda con el contrato. Devuelve (lineas de evidencia, [(codigo, texto)])."""
    lines, problems = [], []
    for cell in cells:
        delta = None if cell.stored is None or cell.expected is None else cell.stored - cell.expected
        line = (
            f"[T3-K] {context} {cell.label}: esperado={fmt(cell.expected)} "
            f"almacenado={fmt(cell.stored)} dif_almacenado={signed(delta)}"
        )
        if cell.has_api:
            api_delta = None if cell.api is None or cell.expected is None else cell.api - cell.expected
            line += f" api={fmt(cell.api)} dif_api={signed(api_delta)}"
        lines.append(line)
        if cell.stored != cell.expected:
            problems.append((
                STORED_CODE,
                f"{cell.label}: almacenado {fmt(cell.stored)} != esperado UTC {fmt(cell.expected)} "
                f"(diferencia {signed(delta)})",
            ))
        if cell.has_api:
            if cell.api != cell.stored:
                problems.append((
                    API_VS_STORED_CODE,
                    f"{cell.label}: la API devuelve {fmt(cell.api)} y la base guarda {fmt(cell.stored)}",
                ))
            if cell.api != cell.expected:
                problems.append((
                    API_VS_CONTRACT_CODE,
                    f"{cell.label}: la API devuelve {fmt(cell.api)} (como UTC) != esperado {fmt(cell.expected)}",
                ))
    return lines, problems


def fail_if_problems(context, problems):
    """Un unico fallo de deteccion con TODAS las discrepancias acumuladas."""
    if not problems:
        return
    primary = min((code for code, _ in problems), key=CODE_PRIORITY.index)
    body = "\n".join(f"  - [{code}] {text}" for code, text in problems)
    detect_fail(primary, f"{context}: {len(problems)} discrepancia(s)\n{body}")


# ---------------------------------------------------------------------------
# Engines con zona de sesion propia (misma forma que make_app_engine, mas TimeZone)
# ---------------------------------------------------------------------------
def make_zone_engine(url, zone):
    return sa.create_engine(
        url,
        pool_size=2,
        max_overflow=0,
        pool_timeout=15,
        connect_args={
            "application_name": APP_NAME,   # sigue contando en harness.verify_clean / finalize
            "connect_timeout": 10,
            "options": f"-c lock_timeout=60000 -c idle_in_transaction_session_timeout=120000 -c TimeZone={zone}",
        },
    )


class ZoneLab:
    """Engines por zona y cambio TEMPORAL de harness.sessionmaker, siempre restaurado."""

    def __init__(self, harness, url):
        self.harness = harness
        self.url = url
        self.original = harness.sessionmaker
        self.engines = {}
        self.connection_zones = {}   # zona pedida -> [SHOW TimeZone de cada conexion nueva]
        self.closed = False

    def engine(self, zone):
        engine = self.engines.get(zone)
        if engine is None:
            engine = make_zone_engine(self.url, zone)
            seen = self.connection_zones.setdefault(zone, [])

            @event.listens_for(engine, "connect")
            def remember_zone(dbapi_connection, _record):
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("SHOW TimeZone")
                    seen.append(cursor.fetchone()[0])
                finally:
                    cursor.close()
                dbapi_connection.rollback()

            self.engines[zone] = engine
        return engine

    @contextmanager
    def use(self, zone):
        """Las peticiones de la aplicacion dentro del bloque usan sesiones con esta zona."""
        engine = self.engine(zone)
        previous = self.harness.sessionmaker
        self.harness.sessionmaker = sessionmaker(bind=engine, class_=InstrumentedSession, autoflush=False)
        try:
            yield engine
        finally:
            self.harness.sessionmaker = previous

    def require_zone_applied(self, zone):
        seen = self.connection_zones.get(zone, [])
        if not seen:
            infra_fail("SESSION_ZONE_NOT_OBSERVED", f"ninguna conexion de la zona {zone} llego a abrirse")
        wrong = sorted({value for value in seen if value != zone})
        if wrong:
            infra_fail(
                "SESSION_ZONE_NOT_APPLIED",
                f"se pidio TimeZone={zone} y las conexiones informaron {wrong} (todas: {seen})",
            )

    def close(self):
        """Restaura el sessionmaker original y cierra todos los engines. Idempotente."""
        if self.closed:
            return
        self.closed = True
        self.harness.sessionmaker = self.original
        errors = []
        for zone, engine in list(self.engines.items()):
            try:
                engine.dispose()
            except Exception as exc:  # noqa: BLE001 - se informa abajo
                errors.append(f"{zone}: {type(exc).__name__}: {exc}")
        self.engines.clear()
        if self.harness.sessionmaker is not self.original:
            errors.append("harness.sessionmaker no quedo restaurado")
        if errors:
            infra_fail("ZONE_LAB_CLEANUP_FAILED", "; ".join(errors))


@pytest.fixture()
def zone_lab(harness, pg):
    lab = ZoneLab(harness, pg.target.url)
    try:
        yield lab
    finally:
        lab.close()   # tambien si la prueba fallo o lanzo una excepcion


# ---------------------------------------------------------------------------
# Lecturas directas (observador independiente, AUTOCOMMIT) y peticiones
# ---------------------------------------------------------------------------
def read_row(pg, sql, **params):
    with pg.observer_engine.connect() as conn:
        return dict(conn.execute(sa.text(sql), params).mappings().one())


def utc_clock(pg):
    with pg.observer_engine.connect() as conn:
        return conn.execute(sa.text("SELECT clock_timestamp() AT TIME ZONE 'UTC'")).scalar_one()


def require_timestamp_columns(pg, table, columns):
    with pg.observer_engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :table"
            ),
            {"table": table},
        ).all()
    found = {name: data_type for name, data_type in rows}
    wrong = {c: found.get(c) for c in columns if found.get(c) != TIMESTAMP_TYPE}
    if wrong:
        infra_fail("COLUMN_NOT_TIMESTAMP_WITHOUT_TIME_ZONE", f"{table}: se esperaba '{TIMESTAMP_TYPE}', hay {wrong}")


def call(h, label, method, url, body=None, expect=200):
    """Peticion por la API (admin), esperando a que su sesion se cierre. Un estado inesperado es
    un fallo del montaje, no un defecto de fechas."""
    handle = h.start_request(label, method, url, json_body=body)
    outcome = handle.result()
    if not h.wait_settled(handle):
        infra_fail("REQUEST_SESSION_NOT_CLOSED", f"la sesion de {label} no se cerro")
    if outcome.status != expect:
        infra_fail("FLOW_STEP_REJECTED", f"{label} {method} {url}: se esperaba {expect} y {outcome.describe()}")
    return outcome


# ---------------------------------------------------------------------------
# Nivel 1: sonda de PostgreSQL (una sola conexion)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("zone", ZONES)
def test_t3k_session_timezone_probe_aware_vs_naive_literal(pg, zone):
    """TEMP table creada, rellenada y leida en LA MISMA conexion, con SHOW TimeZone en ella."""
    aware = PROBE_AT
    naive = PROBE_AT.replace(tzinfo=None)
    literals = {"aware": adapt(aware).getquoted().decode(), "naive": adapt(naive).getquoted().decode()}
    engine = make_zone_engine(pg.target.url, zone)
    try:
        with engine.connect() as conn:
            shown = conn.execute(sa.text("SHOW TimeZone")).scalar_one()
            if shown != zone:
                infra_fail("SESSION_ZONE_NOT_APPLIED", f"sonda: se pidio TimeZone={zone} y la conexion informa {shown!r}")
            try:
                conn.execute(sa.text(
                    "CREATE TEMP TABLE cf_t3k_probe (label text PRIMARY KEY, v timestamp without time zone)"
                ))
            except sa.exc.ProgrammingError as exc:
                infra_fail("TEMP_TABLE_NOT_ALLOWED", f"el rol de pruebas no puede crear tablas TEMP: {exc.orig}")
            conn.execute(sa.text("INSERT INTO cf_t3k_probe (label, v) VALUES ('aware', :v)"), {"v": aware})
            conn.execute(sa.text("INSERT INTO cf_t3k_probe (label, v) VALUES ('naive', :v)"), {"v": naive})
            rows = conn.execute(
                sa.text("SELECT label, v::text AS v, pg_typeof(v)::text AS typ FROM cf_t3k_probe ORDER BY label")
            ).all()
            still_shown = conn.execute(sa.text("SHOW TimeZone")).scalar_one()
            conn.rollback()   # el DDL es transaccional: la tabla TEMP desaparece
    finally:
        engine.dispose()

    stored = {label: parse_iso(text) for label, text, _typ in rows}
    types = {typ for _label, _text, typ in rows}
    if still_shown != zone:
        infra_fail("SESSION_ZONE_CHANGED_DURING_PROBE", f"TimeZone={zone} al empezar y {still_shown!r} al terminar")
    if types != {TIMESTAMP_TYPE}:
        infra_fail("PROBE_COLUMN_TYPE_UNEXPECTED", f"tipos de la sonda: {sorted(types)}")

    expected_aware = zone_local_naive(aware, zone)   # hora local de la zona de la sesion
    expected_naive = naive                           # un literal sin zona no cambia
    print(
        f"[T3-K] sonda zona={zone} SHOW TimeZone={shown} (misma conexion)\n"
        f"[T3-K]   literal aware enviado por psycopg2: {literals['aware']}\n"
        f"[T3-K]   literal naive enviado por psycopg2: {literals['naive']}\n"
        f"[T3-K]   aware -> almacenado={fmt(stored['aware'])} (esperado en la zona de la sesion={fmt(expected_aware)}; "
        f"el contrato UTC seria {fmt(utc_naive(aware))})\n"
        f"[T3-K]   naive -> almacenado={fmt(stored['naive'])} (esperado={fmt(expected_naive)})"
    )
    problems = []
    if stored["aware"] != expected_aware:
        problems.append((
            PROBE_AWARE_CODE,
            f"zona {zone}: el literal con zona se guardo como {fmt(stored['aware'])} y la hipotesis predice "
            f"{fmt(expected_aware)}",
        ))
    if stored["naive"] != expected_naive:
        problems.append((
            PROBE_NAIVE_CODE,
            f"zona {zone}: el literal sin zona se guardo como {fmt(stored['naive'])} y debia quedar {fmt(expected_naive)}",
        ))
    fail_if_problems(f"sonda zona={zone}", problems)


# ---------------------------------------------------------------------------
# Nivel 2: aplicacion (endpoints reales), escritura x lectura
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("write_zone,read_zone", WRITE_READ)
def test_t3k_session_timezone_shipment_dates_write_x_read(harness, zone_lab, monkeypatch, write_zone, read_zone):
    """assign -> in_transit -> delivered escribiendo con sesiones en `write_zone`; la lectura por
    la API se hace con sesiones en `read_zone`; el almacenamiento se contrasta por SQL directo."""
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    shipment_id = seeded.shipment_ids[0]
    tag = f"{ZONE_LABEL[write_zone]}-{ZONE_LABEL[read_zone]}"
    context = f"escritura={write_zone} lectura={read_zone}"
    require_timestamp_columns(h.pg, "shipments", ("assigned_at", "estimated_delivery", "actual_delivery"))

    # --- escritura: reloj determinista en los modulos que generan las fechas (produccion intacta)
    with monkeypatch.context() as patch:
        patch.setattr(shipments_module, "datetime", fixed_datetime(ASSIGN_AT))
        patch.setattr(lifecycle_module, "datetime", fixed_datetime(DELIVER_AT))
        with zone_lab.use(write_zone):
            assigned = call(h, f"assign-{tag}", "POST", f"/api/shipments/{shipment_id}/assign")
            if assigned.created is not True:
                infra_fail("FLOW_STEP_REJECTED", f"assign no creo la asignacion: {assigned.describe()}")
            call(h, f"transit-{tag}", "PATCH", f"/api/shipments/{shipment_id}/status", {"status": "in_transit"})
            call(h, f"deliver-{tag}", "PATCH", f"/api/shipments/{shipment_id}/status", {"status": "delivered"})
            zone_lab.require_zone_applied(write_zone)

    # --- almacenado: SQL directo; `timestamp::text` no depende de la zona de ninguna sesion
    row = read_row(
        h.pg,
        "SELECT assigned_at::text AS assigned_at, estimated_delivery::text AS estimated_delivery, "
        "actual_delivery::text AS actual_delivery FROM shipments WHERE id = :id",
        id=str(shipment_id),
    )

    # --- devuelto: por la API, con sesiones en la zona de lectura
    with zone_lab.use(read_zone):
        listing = call(h, f"list-{tag}", "GET", "/api/shipments?status=delivered")
        zone_lab.require_zone_applied(read_zone)
    api = next((item for item in listing.body if item["id"] == str(shipment_id)), None)
    if api is None:
        infra_fail("SHIPMENT_NOT_IN_API_LIST", f"GET /api/shipments?status=delivered no incluye {shipment_id}")

    expected = {
        "assigned_at": utc_naive(ASSIGN_AT),
        "estimated_delivery": utc_naive(ASSIGN_AT) + timedelta(hours=4),
        "actual_delivery": utc_naive(DELIVER_AT),
    }
    cells = [
        Cell(
            label=f"shipments.{column}",
            expected=expected[column],
            stored=parse_iso(row[column]),
            api=parse_iso(api[column]),
            has_api=True,
        )
        for column in ("assigned_at", "estimated_delivery", "actual_delivery")
    ]
    lines, problems = evaluate(context, cells)
    print("\n".join(lines))
    zone_lab.close()
    h.verify_clean()
    fail_if_problems(context, problems)


@pytest.mark.parametrize("write_zone", ZONES)
def test_t3k_session_timezone_model_defaults_created_at(harness, zone_lab, monkeypatch, write_zone):
    """created_at de users, vehicles y drivers con el DEFAULT del modelo (aware UTC), sin valor
    explicito. Reloj determinista: monkeypatch de app.models.datetime. Sin endpoint que los
    exponga: solo SQL directo."""
    h = harness
    h.seed(shipments=0, vehicles=0, drivers=0)
    require_timestamp_columns(h.pg, "users", ("created_at",))
    require_timestamp_columns(h.pg, "vehicles", ("created_at",))
    require_timestamp_columns(h.pg, "drivers", ("created_at",))
    context = f"escritura={write_zone} defaults"
    user_id, vehicle_id, driver_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    with monkeypatch.context() as patch:
        patch.setattr(models_module, "datetime", fixed_datetime(DEFAULTS_AT))
        with Session(zone_lab.engine(write_zone)) as session:
            shown = session.execute(sa.text("SHOW TimeZone")).scalar_one()
            if shown != write_zone:
                infra_fail("SESSION_ZONE_NOT_APPLIED", f"se pidio TimeZone={write_zone} y la sesion informa {shown!r}")
            session.add(User(id=user_id, email=f"t3k-{user_id}@example.com", password_hash="x", role=UserRole.driver))
            session.add(Vehicle(
                id=vehicle_id, plate=f"T3K-{vehicle_id.hex[:6]}", type=VehicleType.van,
                capacity_kg=1000, status=VehicleStatus.available,
            ))
            session.add(Driver(id=driver_id, user_id=user_id, name="T3K", status=DriverStatus.available))
            session.commit()
    zone_lab.require_zone_applied(write_zone)

    cells = [
        Cell(
            label=f"{table}.created_at",
            expected=utc_naive(DEFAULTS_AT),
            stored=parse_iso(read_row(h.pg, f"SELECT created_at::text AS v FROM {table} WHERE id = :id", id=str(row_id))["v"]),
        )
        for table, row_id in (("users", user_id), ("vehicles", vehicle_id), ("drivers", driver_id))
    ]
    lines, problems = evaluate(context, cells)
    print("\n".join(lines))
    zone_lab.close()
    h.verify_clean()
    fail_if_problems(context, problems)


@pytest.mark.parametrize("zone", ZONES)
def test_t3k_session_timezone_orders_created_at_control(harness, zone_lab, zone):
    """Control: orders.created_at ya se genera naive y en UTC explicito dentro de PostgreSQL
    (clock_timestamp() AT TIME ZONE 'UTC'): no debe depender de la zona de la sesion."""
    h = harness
    h.seed(shipments=0, vehicles=0, drivers=0)
    require_timestamp_columns(h.pg, "orders", ("created_at",))
    context = f"orders.created_at zona={zone}"

    with zone_lab.use(zone):
        before = utc_clock(h.pg)
        created = call(
            h, f"create-{ZONE_LABEL[zone]}", "POST", "/api/orders",
            {"customer_name": "T3K", "origin_address": "A", "destination_address": "B"}, expect=201,
        )
        after = utc_clock(h.pg)
        zone_lab.require_zone_applied(zone)

    order_id = created.body["id"]
    stored = parse_iso(read_row(h.pg, "SELECT created_at::text AS v FROM orders WHERE id = :id", id=order_id)["v"])
    api = parse_iso(created.body["created_at"])
    print(
        f"[T3-K] {context}: reloj UTC antes={fmt(before)} almacenado={fmt(stored)} api={fmt(api)} "
        f"reloj UTC despues={fmt(after)}"
    )
    problems = []
    if stored is None or not (before <= stored <= after):
        problems.append((
            ORDERS_CLOCK_CODE,
            f"almacenado {fmt(stored)} fuera de la ventana [{fmt(before)}, {fmt(after)}] del reloj UTC de PostgreSQL",
        ))
    if api != stored:
        problems.append((API_VS_STORED_CODE, f"orders.created_at: la API devuelve {fmt(api)} y la base guarda {fmt(stored)}"))
    zone_lab.close()
    h.verify_clean()
    fail_if_problems(context, problems)


# ---------------------------------------------------------------------------
# Ampliacion: valores aware con zona distinta de UTC (-05:00)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("write_zone,read_zone", WRITE_READ)
def test_t3k_session_timezone_non_utc_aware_shipment_dates_write_x_read(
    harness, zone_lab, monkeypatch, write_zone, read_zone
):
    """El reloj de la aplicacion devuelve valores aware -05:00 (el mismo instante que en la prueba
    anterior). assign -> in_transit -> delivered escribe con sesiones en `write_zone`; la API lee con
    `read_zone`; el almacenamiento se contrasta por SQL directo. El valor guardado debe ser el UTC."""
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    shipment_id = seeded.shipment_ids[0]
    tag = f"nonutc-{ZONE_LABEL[write_zone]}-{ZONE_LABEL[read_zone]}"
    context = f"reloj=-05:00 escritura={write_zone} lectura={read_zone}"
    require_timestamp_columns(h.pg, "shipments", ("assigned_at", "estimated_delivery", "actual_delivery"))

    with monkeypatch.context() as patch:
        patch.setattr(shipments_module, "datetime", fixed_datetime(ASSIGN_AT, as_tzinfo=MINUS_5))
        patch.setattr(lifecycle_module, "datetime", fixed_datetime(DELIVER_AT, as_tzinfo=MINUS_5))
        with zone_lab.use(write_zone):
            assigned = call(h, f"assign-{tag}", "POST", f"/api/shipments/{shipment_id}/assign")
            if assigned.created is not True:
                infra_fail("FLOW_STEP_REJECTED", f"assign no creo la asignacion: {assigned.describe()}")
            call(h, f"transit-{tag}", "PATCH", f"/api/shipments/{shipment_id}/status", {"status": "in_transit"})
            call(h, f"deliver-{tag}", "PATCH", f"/api/shipments/{shipment_id}/status", {"status": "delivered"})
            zone_lab.require_zone_applied(write_zone)

    row = read_row(
        h.pg,
        "SELECT assigned_at::text AS assigned_at, estimated_delivery::text AS estimated_delivery, "
        "actual_delivery::text AS actual_delivery FROM shipments WHERE id = :id",
        id=str(shipment_id),
    )
    with zone_lab.use(read_zone):
        listing = call(h, f"list-{tag}", "GET", "/api/shipments?status=delivered")
        zone_lab.require_zone_applied(read_zone)
    api = next((item for item in listing.body if item["id"] == str(shipment_id)), None)
    if api is None:
        infra_fail("SHIPMENT_NOT_IN_API_LIST", f"GET /api/shipments?status=delivered no incluye {shipment_id}")

    expected = {
        "assigned_at": utc_naive(ASSIGN_AT),
        "estimated_delivery": utc_naive(ASSIGN_AT) + timedelta(hours=4),
        "actual_delivery": utc_naive(DELIVER_AT),
    }
    cells = [
        Cell(
            label=f"shipments.{column}",
            expected=expected[column],
            stored=parse_iso(row[column]),
            api=parse_iso(api[column]),
            has_api=True,
        )
        for column in ("assigned_at", "estimated_delivery", "actual_delivery")
    ]
    lines, problems = evaluate(context, cells)
    print("\n".join(lines))
    zone_lab.close()
    h.verify_clean()
    fail_if_problems(context, problems)


@pytest.mark.parametrize("write_zone", ZONES)
def test_t3k_session_timezone_non_utc_aware_orm_values_for_every_column(harness, zone_lab, write_zone):
    """Valores EXPLICITOS aware -05:00 escritos con el ORM en las siete columnas, bajo sesion UTC y
    America/Bogota: SQL directo debe dar siempre el UTC. (Ningun endpoint acepta fechas del cliente:
    esta es la unica via de probar «un valor con zona distinta de UTC se convierte».)"""
    h = harness
    h.seed(shipments=0, vehicles=0, drivers=0)
    for table, columns in (
        ("users", ("created_at",)), ("vehicles", ("created_at",)), ("drivers", ("created_at",)),
        ("orders", ("created_at",)),
        ("shipments", ("assigned_at", "estimated_delivery", "actual_delivery")),
    ):
        require_timestamp_columns(h.pg, table, columns)
    context = f"escritura={write_zone} valores aware -05:00 (ORM)"
    user_id, vehicle_id, driver_id, order_id, shipment_id = (uuid.uuid4() for _ in range(5))

    def local(instant):
        return instant.astimezone(MINUS_5)

    with Session(zone_lab.engine(write_zone)) as session:
        shown = session.execute(sa.text("SHOW TimeZone")).scalar_one()
        if shown != write_zone:
            infra_fail("SESSION_ZONE_NOT_APPLIED", f"se pidio TimeZone={write_zone} y la sesion informa {shown!r}")
        session.add_all([
            User(id=user_id, email=f"t3k-{user_id}@example.com", password_hash="x", role=UserRole.driver,
                 created_at=local(DEFAULTS_AT)),
            Vehicle(id=vehicle_id, plate=f"T3K-{vehicle_id.hex[:6]}", type=VehicleType.van, capacity_kg=1000,
                    status=VehicleStatus.available, created_at=local(DEFAULTS_AT)),
            Driver(id=driver_id, user_id=user_id, name="T3K", status=DriverStatus.available,
                   created_at=local(DEFAULTS_AT)),
            Order(id=order_id, customer_name="T3K", origin_address="A", destination_address="B",
                  priority=OrderPriority.normal, status=OrderStatus.delivered, created_at=local(PROBE_AT)),
            Shipment(id=shipment_id, order_id=order_id, status=OrderStatus.delivered,
                     assigned_at=local(ASSIGN_AT), estimated_delivery=local(ASSIGN_AT + timedelta(hours=4)),
                     actual_delivery=local(DELIVER_AT)),
        ])
        session.commit()
    zone_lab.require_zone_applied(write_zone)

    shipment_row = read_row(
        h.pg,
        "SELECT assigned_at::text AS assigned_at, estimated_delivery::text AS estimated_delivery, "
        "actual_delivery::text AS actual_delivery FROM shipments WHERE id = :id",
        id=str(shipment_id),
    )
    cells = [
        Cell(
            label=f"{table}.created_at",
            expected=utc_naive(expected_instant),
            stored=parse_iso(read_row(h.pg, f"SELECT created_at::text AS v FROM {table} WHERE id = :id", id=str(row_id))["v"]),
        )
        for table, row_id, expected_instant in (
            ("users", user_id, DEFAULTS_AT), ("vehicles", vehicle_id, DEFAULTS_AT),
            ("drivers", driver_id, DEFAULTS_AT), ("orders", order_id, PROBE_AT),
        )
    ] + [
        Cell(label=f"shipments.{column}", expected=utc_naive(instant), stored=parse_iso(shipment_row[column]))
        for column, instant in (
            ("assigned_at", ASSIGN_AT),
            ("estimated_delivery", ASSIGN_AT + timedelta(hours=4)),
            ("actual_delivery", DELIVER_AT),
        )
    ]
    lines, problems = evaluate(context, cells)
    print("\n".join(lines))
    zone_lab.close()
    h.verify_clean()
    fail_if_problems(context, problems)
