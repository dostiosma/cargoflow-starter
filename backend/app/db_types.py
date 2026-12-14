"""Tipos de columna propios.

GUID: UUID portable; usa el UUID nativo de PostgreSQL en produccion,
y CHAR(32) en SQLite para poder correr los tests sin una Postgres real.

UtcDateTime: fecha y hora que SIEMPRE se guarda como UTC sin zona (timestamp without time zone).
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.types import CHAR, TypeDecorator


class GUID(TypeDecorator):
    impl = CHAR
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PGUUID(as_uuid=True))
        return dialect.type_descriptor(CHAR(32))

    def process_bind_param(self, value, dialect):
        if value is None:
            return value
        if dialect.name == "postgresql":
            return str(value)
        if not isinstance(value, uuid.UUID):
            return uuid.UUID(str(value)).hex
        return value.hex

    def process_result_value(self, value, dialect):
        if value is None:
            return value
        if isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(value)


class UtcDateTime(TypeDecorator):
    """timestamp without time zone que se guarda siempre como UTC sin zona.

    Contrato: CARGOFLOW_MASTER_SPEC.md, seccion 6, «Convencion temporal de las columnas timestamp»,
    clausula «Escritura»: un valor con zona se convierte a UTC y se le quita la zona; un valor sin
    zona se toma como UTC; la normalizacion no depende de la zona horaria de la sesion de PostgreSQL
    ni de la del servidor, y aplica tambien a los defaults que genera la aplicacion.

    Sin esta normalizacion psycopg2 envia un datetime con zona como literal timestamptz y PostgreSQL
    lo convierte a timestamp con la TimeZone de la SESION (con America/Bogota se guardaba 5 h antes).
    Al entregarle un valor sin zona el literal es timestamp y la sesion ya no interviene.

    La lectura no cambia: PostgreSQL devuelve el valor sin zona y se entrega tal cual; se interpreta
    como UTC (spec, misma seccion, clausula «Lectura»). El DDL tampoco cambia (timestamp sin zona).
    El atributo de un objeto ORM conserva el valor que se le asigno hasta que se recarga.
    """

    impl = DateTime
    cache_ok = True

    def __init__(self):
        super().__init__(timezone=False)

    def process_bind_param(self, value, dialect):
        # Aware segun Python: tzinfo presente Y utcoffset() no nulo; lo demas se deja pasar
        # (None, datetime sin zona, o un tipo que decide el tipo base).
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        return value
