"""UtcDateTime (app/db_types.py): normaliza a UTC sin zona al enlazar el parametro.

Contrato (CARGOFLOW_MASTER_SPEC.md, seccion 6, «Convencion temporal de las columnas timestamp»,
clausula «Escritura»): un valor con zona se convierte a UTC y se le quita la zona; un valor sin
zona se toma como UTC; la normalizacion no depende de la zona horaria de la sesion de PostgreSQL;
aplica a toda columna timestamp que la aplicacion escribe, incluidos los defaults.

Estas pruebas no usan ninguna base de datos real: SQLite en memoria y la compilacion para el
dialecto postgresql+psycopg2 (sin conexion). La demostracion contra PostgreSQL es T3-K.
"""
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from psycopg2.extensions import adapt
from sqlalchemy import Column, Integer, func, select
from sqlalchemy.dialects.postgresql import psycopg2 as pg_psycopg2
from sqlalchemy.orm import Session, declarative_base
from sqlalchemy.schema import CreateTable

from app import db_types
from app.models import Driver, Order, Shipment, User, Vehicle

UTC = timezone.utc
MINUS_5 = timezone(timedelta(hours=-5), "COT")
INSTANT = datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=UTC)
EXPECTED = datetime(2026, 1, 15, 15, 0, 0, 123456)   # UTC sin zona
PG = pg_psycopg2.dialect()

DATE_COLUMNS = (
    (User, "created_at"),
    (Vehicle, "created_at"),
    (Driver, "created_at"),
    (Order, "created_at"),
    (Shipment, "assigned_at"),
    (Shipment, "estimated_delivery"),
    (Shipment, "actual_delivery"),
)


def make_type():
    # Se resuelve dentro de cada prueba: mientras el tipo no exista, cada prueba falla por si sola.
    return db_types.UtcDateTime()


def bind(value, dialect=PG):
    return make_type().process_bind_param(value, dialect)


class NoOffset(tzinfo):
    """tzinfo presente pero sin desplazamiento: segun Python, el datetime sigue siendo naive."""

    def utcoffset(self, dt):
        return None

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return "SIN-OFFSET"


# --------------------------------------------------------------------------------------------
# Conversion en process_bind_param
# --------------------------------------------------------------------------------------------
def test_aware_utc_value_only_loses_its_zone():
    assert bind(INSTANT) == EXPECTED
    assert bind(INSTANT).tzinfo is None


@pytest.mark.parametrize(
    "aware",
    [
        pytest.param(datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5), id="menos-05-00"),
        pytest.param(datetime(2026, 1, 15, 20, 30, 0, 123456, tzinfo=timezone(timedelta(hours=5, minutes=30))), id="mas-05-30"),
        pytest.param(datetime(2026, 1, 16, 4, 0, 0, 123456, tzinfo=timezone(timedelta(hours=13))), id="mas-13-00-cruza-de-dia"),
        pytest.param(datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=ZoneInfo("America/Bogota")), id="zoneinfo-bogota"),
    ],
)
def test_aware_non_utc_values_of_the_same_instant_become_the_same_utc_value(aware):
    assert aware.astimezone(UTC) == INSTANT        # precondicion: es el mismo instante
    assert bind(aware) == EXPECTED
    assert bind(aware).tzinfo is None


def test_aware_value_in_a_dst_zone_is_converted_with_its_real_offset():
    summer = datetime(2026, 7, 15, 11, 0, 0, 123456, tzinfo=ZoneInfo("America/New_York"))   # UTC-4
    winter = datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=ZoneInfo("America/New_York"))   # UTC-5
    assert bind(summer) == datetime(2026, 7, 15, 15, 0, 0, 123456)
    assert bind(winter) == datetime(2026, 1, 15, 15, 0, 0, 123456)


def test_naive_value_is_taken_as_utc_and_kept_unchanged():
    assert bind(EXPECTED) == EXPECTED
    assert bind(EXPECTED) is EXPECTED


def test_none_passes_through():
    assert bind(None) is None


def test_tzinfo_without_offset_is_still_naive():
    value = datetime(2026, 1, 15, 15, 0, 0, 123456, tzinfo=NoOffset())
    assert value.utcoffset() is None
    assert bind(value) is value


@pytest.mark.parametrize("value", ["2026-01-15 15:00:00", date(2026, 1, 15), 1768489200, b"x"])
def test_values_that_are_not_datetimes_are_not_touched(value):
    assert bind(value) is value


def test_result_value_is_the_identity():
    kind = make_type()
    assert kind.process_result_value(None, PG) is None
    assert kind.process_result_value(EXPECTED, PG) is EXPECTED
    assert kind.process_result_value(EXPECTED, PG).tzinfo is None


def test_the_type_is_a_datetime_without_time_zone_and_is_cacheable():
    kind = make_type()
    assert isinstance(kind.impl, sa.DateTime)
    assert kind.impl.timezone is False
    assert kind.cache_ok is True
    with pytest.raises(TypeError):
        db_types.UtcDateTime(timezone=True)       # no se puede pedir timestamptz


# --------------------------------------------------------------------------------------------
# DDL y literal enviado a PostgreSQL (sin conexion)
# --------------------------------------------------------------------------------------------
def test_ddl_for_postgresql_stays_timestamp_without_time_zone():
    for model, expected_columns in ((User, 1), (Vehicle, 1), (Driver, 1), (Order, 1), (Shipment, 3)):
        ddl = str(CreateTable(model.__table__).compile(dialect=PG))
        assert ddl.count("TIMESTAMP WITHOUT TIME ZONE") == expected_columns, ddl
        assert "WITH TIME ZONE" not in ddl.replace("WITHOUT TIME ZONE", ""), ddl


def test_ddl_of_the_decorated_type_is_timestamp_without_time_zone():
    base = declarative_base()

    class Probe(base):
        __tablename__ = "probe"
        id = Column(Integer, primary_key=True)
        moment = Column(make_type())

    ddl = str(CreateTable(Probe.__table__).compile(dialect=PG))
    assert "moment TIMESTAMP WITHOUT TIME ZONE" in ddl


@pytest.mark.parametrize("model,column", DATE_COLUMNS, ids=[f"{m.__tablename__}.{c}" for m, c in DATE_COLUMNS])
def test_every_model_date_column_sends_a_timestamp_literal_to_postgresql(model, column):
    """Con el tipo, psycopg2 ya no recibe un datetime con zona (literal ::timestamptz, que
    PostgreSQL convertiria con la zona de la sesion) sino uno sin zona (literal ::timestamp)."""
    kind = model.__table__.c[column].type
    processor = kind.dialect_impl(PG).bind_processor(PG)
    assert processor is not None, f"{model.__tablename__}.{column} no normaliza al enlazar"
    literals = {
        adapt(processor(value)).getquoted().decode()
        for value in (INSTANT, datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5), EXPECTED)
    }
    assert literals == {"'2026-01-15T15:00:00.123456'::timestamp"}


def test_the_literal_of_an_aware_value_without_the_type_is_timestamptz():
    """Control negativo: lo que psycopg2 enviaria sin normalizar."""
    assert adapt(INSTANT).getquoted().decode().endswith("::timestamptz")


# --------------------------------------------------------------------------------------------
# Comportamiento extremo a extremo con SQLite en memoria (Core)
# --------------------------------------------------------------------------------------------
def make_probe_table():
    base = declarative_base()

    class Probe(base):
        __tablename__ = "probe"
        id = Column(Integer, primary_key=True)
        moment = Column(make_type())
        moment_default = Column(make_type(), default=lambda: datetime.now(UTC))

    engine = sa.create_engine("sqlite://")
    base.metadata.create_all(engine)
    return engine, Probe


def test_core_insert_update_select_and_filters_normalize_and_return_naive_utc():
    engine, probe = make_probe_table()
    table = probe.__table__
    with engine.begin() as conn:
        conn.execute(table.insert(), [
            {"id": 1, "moment": INSTANT},
            {"id": 2, "moment": datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5)},
            {"id": 3, "moment": EXPECTED},
        ])
        rows = conn.execute(select(table.c.id, table.c.moment).order_by(table.c.id)).all()
        assert [row.moment for row in rows] == [EXPECTED, EXPECTED, EXPECTED]
        assert all(row.moment.tzinfo is None for row in rows)

        conn.execute(table.update().where(table.c.id == 3).values(moment=INSTANT + timedelta(hours=1)))
        assert conn.execute(select(table.c.moment).where(table.c.id == 3)).scalar_one() == EXPECTED + timedelta(hours=1)

        # un filtro con un valor aware tambien se normaliza
        at_or_after = conn.execute(
            select(table.c.id).where(table.c.moment >= datetime(2026, 1, 15, 10, 0, 0, 123456, tzinfo=MINUS_5)).order_by(table.c.id)
        ).scalars().all()
        assert at_or_after == [1, 2, 3]
        assert conn.execute(select(func.max(table.c.moment))).scalar_one() == EXPECTED + timedelta(hours=1)
        assert conn.execute(select(func.max(table.c.moment))).scalar_one().tzinfo is None


def test_an_aware_python_default_is_stored_as_utc_without_zone():
    engine, probe = make_probe_table()
    before = datetime.now(UTC).replace(tzinfo=None)
    with Session(engine) as session:
        session.add(probe(id=1))
        session.commit()
        stored = session.get(probe, 1).moment_default
    after = datetime.now(UTC).replace(tzinfo=None)
    assert stored.tzinfo is None
    assert before <= stored <= after
