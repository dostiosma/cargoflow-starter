"""Migracion 0003 (orders.created_at NOT NULL) sobre PostgreSQL real, en un esquema propio.

No toca las tablas del arnes: crea un esquema temporal con un `orders` minimo (la migracion usa
nombres sin calificar y su guard mira `current_schema()`), la ejecuta con el MISMO archivo que se
corre a mano y comprueba (a) que aplica sin tocar los datos, (b) que ABORTA sin modificar nada y con
un mensaje claro si hay nulos o si la precision/tipo de la columna no es el exigido.
"""
import pathlib
import uuid

import pytest

pytestmark = pytest.mark.pg_concurrency

MIGRATION = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "0003_orders_created_at_not_null.sql"


@pytest.fixture()
def schema(pg):
    name = f"mig_{uuid.uuid4().hex[:10]}"
    raw = pg.holder_engine.raw_connection()
    dbapi = raw.driver_connection  # la conexion psycopg2 real (el proxy del pool no propaga `autocommit`)
    dbapi.autocommit = True
    cur = dbapi.cursor()
    cur.execute(f"CREATE SCHEMA {name}")
    cur.execute(f"SET search_path TO {name}")
    try:
        yield cur
    finally:
        try:
            cur.execute("ROLLBACK")  # por si la migracion aborto y dejo la transaccion en estado fallido
        except Exception:  # noqa: BLE001
            pass
        cur.execute("RESET search_path")
        cur.execute(f"DROP SCHEMA {name} CASCADE")
        cur.close()
        dbapi.autocommit = False  # la conexion vuelve al pool: los retenedores necesitan transacciones reales
        raw.close()


def _orders(cur, column_type="timestamp", rows=(("2026-01-01 08:00:00.123456",), ("2026-01-02 09:00:00",))):
    cur.execute(f"CREATE TABLE orders (id serial PRIMARY KEY, created_at {column_type})")
    for (value,) in rows:
        cur.execute("INSERT INTO orders (created_at) VALUES (%s)", (value,))


def _nullable(cur):
    cur.execute(
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'orders' AND column_name = 'created_at'"
    )
    return cur.fetchone()[0]


def _snapshot(cur):
    cur.execute("SELECT id, created_at FROM orders ORDER BY id")
    return cur.fetchall()


def test_migration_0003_sets_not_null_without_touching_existing_dates(schema):
    _orders(schema)
    before = _snapshot(schema)
    schema.execute(MIGRATION.read_text(encoding="utf-8"))
    assert _nullable(schema) == "NO"
    assert _snapshot(schema) == before  # no reescribe fechas
    schema.execute(MIGRATION.read_text(encoding="utf-8"))  # idempotente
    assert _nullable(schema) == "NO" and _snapshot(schema) == before


def test_migration_0003_aborts_with_a_clear_message_and_changes_nothing_when_there_are_nulls(schema):
    _orders(schema, rows=(("2026-01-01 08:00:00",), (None,), (None,)))
    before = _snapshot(schema)
    with pytest.raises(Exception) as excinfo:
        schema.execute(MIGRATION.read_text(encoding="utf-8"))
    assert "2 pedido(s) con created_at nulo" in str(excinfo.value) and "se inventan datos" in str(excinfo.value)
    schema.execute("ROLLBACK")  # el guard aborto la transaccion de la migracion
    assert _nullable(schema) == "YES" and _snapshot(schema) == before


@pytest.mark.parametrize("column_type", ["timestamp(3)", "timestamp(0)", "timestamptz"])
def test_migration_0003_aborts_when_the_column_is_not_timestamp_without_time_zone_with_precision_6(schema, column_type):
    _orders(schema, column_type=column_type, rows=(("2026-01-01 08:00:00",),))
    with pytest.raises(Exception) as excinfo:
        schema.execute(MIGRATION.read_text(encoding="utf-8"))
    assert "timestamp without time zone con precision 6" in str(excinfo.value)
    schema.execute("ROLLBACK")
    assert _nullable(schema) == "YES"
