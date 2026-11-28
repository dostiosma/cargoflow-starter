"""T3-E -- dos Shipments DISTINTOS, UN Vehicle y DOS Drivers (con la cola FIFO estricta).

Con un solo vehiculo, B (posterior) no debe terminar con un segundo conductor reservado: A adquiere
primero el punto de serializacion y queda retenida antes del commit con el vehiculo y UN conductor;
B queda bloqueada POR A y, al confirmar A, recibe 400 por falta de vehiculos sin reservar el
segundo conductor.

Nota de diseno: con el punto de serializacion dos asignaciones NUNCA compiten entre si por
Vehicle/Driver, asi que este escenario ya no detecta la mutacion M1-V (Vehicle sin bloqueo): para
eso existen las pruebas de retenedores externos de fila (test_t3f_resource_row_holders.py). Aqui se
comprueba el comportamiento de la cola y que la peticion bloqueada no deja reservas parciales.

Codigo de deteccion: POINT_MISSING (M4): B termino sin esperar a A, que retenia el punto.
"""
import pytest

from .fifo_checks import require_blocked

pytestmark = pytest.mark.pg_concurrency


def test_t3e_gated_two_shipments_one_vehicle_two_drivers(harness):
    h = harness
    seeded = h.seed(shipments=2, vehicles=1, drivers=2)
    s1, s2 = seeded.shipment_ids
    v1 = str(seeded.vehicle_ids[0])
    d1, d2 = (str(d) for d in seeded.driver_ids)

    a = h.start("A", s1, hold=True)
    h.wait_gate(a)
    # A queda detenida antes del commit con el vehiculo y UN conductor (FIFO: V1 y D1).
    assert a.plan.selected == {"vehicle_id": v1, "driver_id": d1}, a.plan.selected
    mid = h.state()
    assert not mid.violations(), mid.violations()
    assert mid.shipments[str(s1)]["status"] == "pending"
    assert mid.vehicles[v1]["status"] == "available"
    assert mid.drivers[d1]["status"] == "available" and mid.drivers[d2]["status"] == "available"
    assert h.events.events == []

    b = h.start("B", s2)
    require_blocked(h, b, a, "POINT_MISSING", "assign sin punto de serializacion")

    h.release(a)
    ra, rb = a.result(), b.result()
    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert rb.status == 400 and "vehiculos" in (rb.detail or "").lower(), rb.describe()
    assert h.wait_settled(b)

    final = h.state()
    assert not final.violations(), final.violations()
    assert final.shipments[str(s1)]["status"] == "assigned"
    assert final.shipments[str(s2)]["status"] == "pending"
    assert final.shipments[str(s2)]["driver_id"] is None, "B reservo el segundo conductor"
    assert final.drivers[d2]["status"] == "available"
    assert [e["shipment_id"] for e in h.events.events] == [str(s1)]
    h.verify_clean()
