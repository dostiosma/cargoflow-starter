"""Serializacion JSON de instantes como UTC explicito (sufijo `Z`).

Contrato: CARGOFLOW_MASTER_SPEC.md, secciones 6, 7 y 14.

`UtcTimestamp` es un `datetime` cuya representacion JSON es siempre un instante UTC:

* un valor sin zona (naive) se interpreta como UTC;
* un valor con zona (aware) se convierte al instante UTC equivalente;
* la conversion ocurre ANTES de generar el texto ISO 8601, que delega en el serializador
  estandar de Pydantic (conserva los microsegundos y escribe `Z` para UTC);
* `None` no pasa por aqui: la nulabilidad la decide cada campo (`UtcTimestamp | None`) y el
  valor nulo sigue siendo `null` en JSON.

Solo afecta a la serializacion JSON (`when_used="json"`): `model_dump()` en modo Python entrega
el objeto `datetime` original sin tocarlo. Tampoco cambia la validacion ni el JSON Schema
(`type: string`, `format: date-time`), ni la persistencia (`UtcDateTime` en `db_types.py`).
"""
from datetime import datetime, timezone
from typing import Annotated

from pydantic import SerializerFunctionWrapHandler, WrapSerializer


def _serialize_as_utc(value: datetime, handler: SerializerFunctionWrapHandler):
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            # Naive segun Python: sin tzinfo, o con tzinfo cuyo utcoffset() es None.
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
    return handler(value)


UtcTimestamp = Annotated[datetime, WrapSerializer(_serialize_as_utc, when_used="json")]
