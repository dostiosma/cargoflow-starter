"""Verificaciones compartidas por las pruebas del contrato FIFO (secciones 6, 7 y 14 del spec)."""
from .harness import detect_fail, infra_fail


def require_blocked(h, waiter, holder, code, what):
    """`waiter` DEBE quedar esperando a `holder` (PostgreSQL lo muestra en pg_blocking_pids).

    Si termina sin esperar, el punto de serializacion (o el bloqueo que se pretende probar) no
    cumple su funcion: [CF-DETECT:<code>]. Si ni termina ni queda bloqueada, es un fallo del montaje.
    """
    verdict = h.wait_blocked_or_done(waiter, holder)
    if verdict == "finished":
        detect_fail(code, f"{what}: {waiter.label} termino SIN esperar a {holder.label}: {waiter.outcome.describe()}")
    if verdict == "stalled":
        infra_fail("WAITER_STALLED", f"{waiter.label} no termino ni quedo bloqueada por {holder.label}. {h.blocked_evidence(waiter, holder)}")
    activity = h.observer.activity(waiter.pid) or {}
    assert activity.get("wait_event_type") == "Lock", activity


def require_finished_without_waiting(h, waiter, holder, code, what):
    """`waiter` DEBE terminar sin esperar a `holder` (p. ej. SKIP LOCKED o una lectura sin bloqueo)."""
    verdict = h.wait_blocked_or_done(waiter, holder)
    if verdict == "blocked":
        detect_fail(code, f"{what}: {waiter.label} espero a {holder.label}. {h.blocked_evidence(waiter, holder)}")
    if verdict == "stalled":
        infra_fail("WAITER_STALLED", f"{waiter.label} no termino ni quedo bloqueada por {holder.label}. {h.blocked_evidence(waiter, holder)}")
    return waiter.result()


def expected_pair(first, vehicles, drivers):
    """Resultado permitido (status A, creado A, status B, creado B) para A (anterior) y B (posterior)
    segun QUIEN ADQUIERE PRIMERO el punto de serializacion y los recursos disponibles (spec seccion 14)."""
    sets = min(vehicles, drivers)
    if first == "A":
        if sets >= 2:
            return (200, True, 200, True)
        if sets == 1:
            return (200, True, 400, None)
        return (400, None, 409, None)
    # B adquiere primero: B es un Shipment posterior y recibe 409; A, despues, segun los recursos.
    return (200, True, 409, None) if sets >= 1 else (400, None, 409, None)


def require_acquired(h, expected, code, what):
    """La peticion retenida debe haber ADQUIRIDO el punto (queda registrada en `acquisitions`).

    Si una mutacion elimina la adquisicion, la peticion no aparece: [CF-DETECT:<code>].
    """
    if h.acquisitions != expected:
        detect_fail(code, f"{what}: orden de adquisicion del punto {h.acquisitions}, esperado {expected}")
