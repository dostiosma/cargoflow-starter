"""T3-D y T3-D-b -- dos Shipments DISTINTOS (A anterior, B posterior) y la cola FIFO estricta.

La invariante (spec seccion 6): NUNCA se asigna un Shipment posterior mientras exista otro anterior
todavia pendiente. El resultado de B depende de QUE PETICION ADQUIERE PRIMERO EL PUNTO DE
SERIALIZACION y de los recursos disponibles, NO del orden en que las peticiones se envian ni
llegan al servidor. «Disponible» = vehiculo y conductor en `available`, sin bloqueo de fila de otra
transaccion. Cada escenario fija los recursos de antemano:

  A adquiere primero, >=2 vehiculos y >=2 conductores : A 200 true; B (tras esperar) 200 true.
  A adquiere primero, recursos para UNO solo           : A 200 true; B 400 y queda pending sin reservas.
                                                         T3-D   = 1 vehiculo + 1 conductor
                                                         T3-D-b = 2 vehiculos + 1 conductor
  A adquiere primero, sin vehiculos o sin conductores  : A 400; B 409 (A sigue pending).
  B adquiere primero, cualquier disponibilidad         : B 409 sin modificar nada; A (despues) 200 true
                                                         si hay un vehiculo y un conductor, 400 si no.

Prueba determinista (`gated`): la compuerta retiene a quien adquiere primero el punto (en su
commit o en su rollback explicito) y PostgreSQL debe mostrar que la otra peticion queda bloqueada
POR ELLA. Prueba de carrera (`race_stress`): ninguna peticion se retiene; se registra quien
adquirio primero el punto y solo se aceptan los resultados que corresponden a ese orden.

Codigos de deteccion (los exige el runner de mutaciones):
  POINT_MISSING   la segunda peticion termino sin esperar a la primera, que retenia el punto
                  (M4: assign sin punto de serializacion).
"""
import threading

import pytest

from .fifo_checks import expected_pair, require_acquired, require_blocked
from .harness import stress_iterations

pytestmark = pytest.mark.pg_concurrency

POINT = "assign sin punto de serializacion"


def _a_first(h, *, vehicles, drivers):
    """A (S1, anterior) adquiere el punto y queda retenida; B (S2) queda bloqueada POR A.
    Devuelve (seeded, a, b) con B esperando; el llamador libera A."""
    seeded = h.seed(shipments=2, vehicles=vehicles, drivers=drivers)
    s1, s2 = seeded.shipment_ids
    a = h.start("A", s1, hold=True)
    h.wait_gate(a)
    require_acquired(h, ["A"], "POINT_MISSING", POINT)
    mid = h.state()
    assert mid.shipments[str(s1)]["status"] == "pending"
    assert h.events.events == []
    b = h.start("B", s2)
    require_blocked(h, b, a, "POINT_MISSING", POINT)
    return seeded, a, b


def _no_reservations_left_by_b(final, seeded, s1_assigned_vehicles):
    s2 = str(seeded.shipment_ids[1])
    assert final.shipments[s2]["status"] == "pending"
    assert final.shipments[s2]["vehicle_id"] is None and final.shipments[s2]["driver_id"] is None
    in_use = [v for v in final.vehicles.values() if v["status"] == "in_use"]
    assert len(in_use) == s1_assigned_vehicles, "B dejo un vehiculo reservado"
    assert len([d for d in final.drivers.values() if d["status"] == "busy"]) == s1_assigned_vehicles, (
        "B dejo un conductor reservado"
    )


def test_t3d_gated_a_first_with_resources_for_both_b_is_also_assigned_after_waiting(harness):
    h = harness
    seeded, a, b = _a_first(h, vehicles=2, drivers=2)
    s1, s2 = (str(s) for s in seeded.shipment_ids)
    h.release(a)
    ra, rb = a.result(), b.result()

    assert (ra.status, ra.created) == (200, True) and (rb.status, rb.created) == (200, True), (ra.describe(), rb.describe())
    assert ra.body["vehicle_id"] == str(seeded.vehicle_ids[0]) and ra.body["driver_id"] == str(seeded.driver_ids[0])
    assert rb.body["vehicle_id"] == str(seeded.vehicle_ids[1]) and rb.body["driver_id"] == str(seeded.driver_ids[1])
    final = h.state()
    assert not final.violations(), final.violations()
    assert h.acquisitions == ["A", "B"]
    assert [e["shipment_id"] for e in h.events.events] == [s1, s2]
    h.verify_clean()


@pytest.mark.parametrize(
    "vehicles, drivers, fragment",
    [(1, 1, "vehiculos"), (2, 1, "conductores")],
    ids=["T3-D_1vehiculo_1conductor", "T3-D-b_2vehiculos_1conductor"],
)
def test_t3d_gated_a_first_with_resources_for_one_b_gets_400_and_stays_pending(harness, vehicles, drivers, fragment):
    h = harness
    seeded, a, b = _a_first(h, vehicles=vehicles, drivers=drivers)
    s1 = str(seeded.shipment_ids[0])
    h.release(a)
    ra, rb = a.result(), b.result()

    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert rb.status == 400 and fragment in (rb.detail or "").lower(), rb.describe()
    assert h.wait_settled(b), "la sesion de B no se cerro"
    final = h.state()
    assert not final.violations(), final.violations()
    assert final.shipments[s1]["status"] == "assigned"
    _no_reservations_left_by_b(final, seeded, 1)
    assert [e["shipment_id"] for e in h.events.events] == [s1]
    h.verify_clean()


@pytest.mark.parametrize("vehicles, drivers", [(0, 1), (1, 0)], ids=["sin_vehiculos", "sin_conductores"])
def test_t3d_gated_a_first_without_resources_a_gets_400_and_b_gets_409(harness, vehicles, drivers):
    h = harness
    seeded, a, b = _a_first(h, vehicles=vehicles, drivers=drivers)
    h.release(a)
    ra, rb = a.result(), b.result()

    assert ra.status == 400, ra.describe()
    assert rb.status == 409 and rb.created is None, rb.describe()  # A sigue pending: B no la adelanta
    assert h.wait_settled(b)
    final = h.state()
    assert not final.violations(), final.violations()
    assert all(s["status"] == "pending" for s in final.shipments.values())
    assert h.events.events == []
    h.verify_clean()


@pytest.mark.parametrize(
    "vehicles, drivers, retry_status",
    [(1, 1, 400), (2, 2, 200)],
    ids=["recursos_para_uno", "recursos_para_ambos"],
)
def test_t3d_gated_b_first_gets_409_and_a_is_assigned_after(harness, vehicles, drivers, retry_status):
    h = harness
    seeded = h.seed(shipments=2, vehicles=vehicles, drivers=drivers)
    s1, s2 = seeded.shipment_ids
    b = h.start("B", s2, hold=True)  # B (posterior) adquiere primero el punto; su 409 termina con rollback retenido
    h.wait_gate(b)
    require_acquired(h, ["B"], "POINT_MISSING", POINT)

    a = h.start("A", s1)
    require_blocked(h, a, b, "POINT_MISSING", POINT)
    h.release(b)
    rb, ra = b.result(), a.result()

    assert rb.status == 409 and rb.created is None, rb.describe()  # B posterior: no adelanta a A
    assert (ra.status, ra.created) == (200, True), ra.describe()   # A, ahora la primera
    assert h.acquisitions == ["B", "A"]
    mid = h.state()
    assert mid.shipments[str(s2)]["status"] == "pending" and mid.shipments[str(s1)]["status"] == "assigned"

    retry = h.start("B2", s2).result()  # B reintenta en la pasada siguiente
    assert retry.status == retry_status, retry.describe()
    final = h.state()
    assert not final.violations(), final.violations()
    h.verify_clean()


def _race_competition(h, *, vehicles, drivers):
    for i in range(stress_iterations()):
        seeded = h.seed(shipments=2, vehicles=vehicles, drivers=drivers)
        s1, s2 = (str(s) for s in seeded.shipment_ids)
        barrier = threading.Barrier(2)
        a = h.start("A", s1, barrier=barrier)
        b = h.start("B", s2, barrier=barrier)
        ra, rb = a.result(), b.result()
        try:
            first = h.acquisitions[0]
            assert sorted(h.acquisitions) == ["A", "B"], h.acquisitions
            want = expected_pair(first, vehicles, drivers)
            got = (ra.status, ra.created, rb.status, rb.created)
            assert got == want, f"adquirio primero {first}: esperado {want}, obtenido {got}"
            final = h.state()
            a_assigned = final.shipments[s1]["status"] == "assigned"
            b_assigned = final.shipments[s2]["status"] == "assigned"
            assert not (b_assigned and not a_assigned), "B (posterior) asignado mientras A seguia pending"
            for sid, ass in ((s1, a_assigned), (s2, b_assigned)):
                if not ass:  # un 400 o un 409 no deja nada reservado
                    assert final.shipments[sid]["vehicle_id"] is None and final.shipments[sid]["driver_id"] is None
            assert not final.violations(), final.violations()
            effective = [e["shipment_id"] for e in h.events.events]
            assert sorted(effective) == sorted(s for s, ok in ((s1, a_assigned), (s2, b_assigned)) if ok), effective
            h.verify_clean()
        except AssertionError as exc:
            raise AssertionError(f"iteracion {i}: {exc}") from None


@pytest.mark.parametrize(
    "vehicles, drivers",
    [(2, 2), (1, 1), (2, 1), (1, 2), (0, 1), (1, 0)],
    ids=["2v2d", "1v1d_T3-D", "2v1d_T3-D-b", "1v2d_T3-E", "0v1d", "1v0d"],
)
def test_t3d_race_stress_two_shipments_any_acquisition_order(harness, vehicles, drivers):
    _race_competition(harness, vehicles=vehicles, drivers=drivers)
