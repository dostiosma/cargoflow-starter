"""Pruebas unitarias del helper `Evidence.check()` de T3-L (sin base de datos).

El helper decide si T3-L detecta un defecto, asi que un falso negativo en el lo vuelve inofensivo.
Se hallo uno: con `nullable=True` solo se comprobaba el caso `text is None`, de modo que si la
prueba esperaba JSON null (p. ej. `actual_delivery` antes de la entrega) y la API devolvia una
fecha valida, no se registraba ninguna discrepancia. La expectativa ahora es explicita
(`expected_null`) y se comprueba en AMBOS sentidos:

  * `expected_null=True`: cualquier valor no nulo falla;
  * `expected_null=False` (por defecto): se espera una fecha y recibir null falla.
"""
from datetime import datetime, timezone

import pytest

from .test_t3l_utc_serialization import CONTRACT_CODE, Evidence

pytestmark = pytest.mark.pg_concurrency_unit

VALID_TEXT = "2026-01-15T15:00:00.120000Z"
VALID_INSTANT = datetime(2026, 1, 15, 15, 0, 0, 120000, tzinfo=timezone.utc)


def problems_of(text, **expectations):
    evidence = Evidence("unidad")
    evidence.check("campo", text, **expectations)
    return evidence.problems


# --------------------------------------------------------------------------- se espera null
def test_expected_null_accepts_a_null_value():
    assert problems_of(None, expected_null=True) == []


@pytest.mark.parametrize(
    "text",
    [
        VALID_TEXT,
        "2026-01-15T15:00:00Z",
        "1999-12-31T23:59:59Z",      # una fecha cualquiera, aunque no sea la del flujo
        "2026-01-15T15:00:00",       # sin sufijo Z: tampoco es null
        "",                          # cadena vacia: falsa en Python, pero no es null
        "no es una fecha",
    ],
)
def test_expected_null_rejects_any_non_null_value(text):
    """El falso negativo hallado: null esperado y la API devuelve un valor."""
    problems = problems_of(text, expected_null=True)
    assert len(problems) == 1
    code, message = problems[0]
    assert code == CONTRACT_CODE
    assert "se esperaba null" in message and repr(text) in message


def test_expected_null_is_shown_in_the_evidence_line():
    evidence = Evidence("unidad")
    evidence.check("campo", None, expected_null=True)
    assert "esperado=null" in evidence.lines[0]


@pytest.mark.parametrize(
    "expectation",
    [{"stored": VALID_INSTANT}, {"expected": VALID_INSTANT}, {"expected_text": VALID_TEXT}],
    ids=["stored", "expected", "expected_text"],
)
def test_expected_null_cannot_be_combined_with_a_value_expectation(expectation):
    # una declaracion contradictoria es un error de la propia prueba, no se resuelve en silencio
    with pytest.raises(ValueError, match="expected_null=True"):
        problems_of(None, expected_null=True, **expectation)


# --------------------------------------------------------------------------- se espera una fecha
@pytest.mark.parametrize(
    "expectation",
    [
        {"stored": VALID_INSTANT},
        {"expected": VALID_INSTANT},
        {"expected_text": VALID_TEXT},
        {"stored": VALID_INSTANT, "expected": VALID_INSTANT, "expected_text": VALID_TEXT},
        {},                                                     # fecha esperada sin mas detalle
        {"expected_null": False},                               # declarado de forma explicita
    ],
    ids=["stored", "expected", "expected_text", "all", "nothing-else", "explicit-false"],
)
def test_expected_date_rejects_null(expectation):
    problems = problems_of(None, **expectation)
    assert len(problems) == 1
    code, message = problems[0]
    assert code == CONTRACT_CODE
    assert "devuelve null" in message and "se esperaba un valor" in message


def test_null_is_never_accepted_by_default():
    assert [code for code, _ in problems_of(None)] == [CONTRACT_CODE]


def test_expected_date_accepts_the_matching_value():
    """Control positivo: el helper no falla siempre."""
    assert problems_of(VALID_TEXT, stored=VALID_INSTANT, expected=VALID_INSTANT, expected_text=VALID_TEXT) == []
    assert problems_of(VALID_TEXT) == []        # solo formato
    assert problems_of(VALID_TEXT, expected_null=False, expected_text=VALID_TEXT) == []


def test_expected_date_still_rejects_a_wrong_value_or_format():
    """Las comprobaciones previas no se debilitan."""
    other = "2026-01-15T16:00:00.120000Z"
    assert [code for code, _ in problems_of(other, expected=VALID_INSTANT)] == [CONTRACT_CODE]
    assert [code for code, _ in problems_of(other, expected_text=VALID_TEXT)] == [CONTRACT_CODE]
    assert len(problems_of(other, stored=VALID_INSTANT)) == 1
    assert len(problems_of("2026-01-15T15:00:00.120000", expected=VALID_INSTANT)) == 1   # sin Z


# --------------------------------------------------------------------------- el fallo final
@pytest.mark.parametrize(
    "text, expectations",
    [(VALID_TEXT, {"expected_null": True}), (None, {"expected_text": VALID_TEXT})],
    ids=["null-expected-value-received", "value-expected-null-received"],
)
def test_finish_fails_with_a_detection_code_in_both_directions(text, expectations):
    evidence = Evidence("unidad")
    evidence.check("campo", text, **expectations)
    with pytest.raises(pytest.fail.Exception, match=rf"\[CF-DETECT:{CONTRACT_CODE}\]"):
        evidence.finish()


def test_finish_does_not_fail_without_discrepancies():
    evidence = Evidence("unidad")
    evidence.check("nulo", None, expected_null=True)
    evidence.check("fecha", VALID_TEXT, expected_text=VALID_TEXT)
    evidence.finish()


def test_the_old_nullable_keyword_no_longer_exists():
    """Ninguna llamada puede conservar por descuido la semantica antigua."""
    with pytest.raises(TypeError):
        Evidence("unidad").check("campo", None, nullable=True)
