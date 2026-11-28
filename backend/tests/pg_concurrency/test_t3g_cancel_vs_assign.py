"""T3-G -- cancelar un pedido y asignar, sobre PostgreSQL real (la cancelacion NO toma el punto).

Cancelar solo RETIRA Shipments de la cola y cambiar su estado no la reordena, asi que no toma el
punto de serializacion: compite por la fila del Shipment. Por eso `assign` conserva SIEMPRE el
FOR UPDATE sobre el Shipment aunque ya tenga el punto.

  * Mismo Shipment (mutacion M3): la cancelacion de A retiene la fila de A sin confirmar y se lanza
    la asignacion de A, que adquiere el punto y espera la fila. Al confirmarse la cancelacion, la
    asignacion responde 200 con assignment_created=false, no reserva recursos ni publica evento de
    asignacion, y A termina `cancelled` (nunca `assigned` tras `cancelled`). Sin el FOR UPDATE
    (M3) la asignacion lee A como `pending`, espera al UPDATE y, al confirmarse la cancelacion,
    lo sobrescribe: A termina `assigned`.
  * Shipments distintos: mientras la cancelacion del primero sigue sin confirmar, la asignacion del
    segundo recibe 409 SIN esperar (la cola se lee con una consulta simple, que no se bloquea con
    filas retenidas) y, confirmada la cancelacion, el segundo queda asignable.

Codigos de deteccion:
  SHIPMENT_LOCK_MISSING    A termino `assigned` tras la cancelacion (M3: sin FOR UPDATE del Shipment).
  HEAD_QUERY_BLOCKED       la consulta del primer pendiente espero una fila retenida.
"""
import pytest

from .fifo_checks import require_blocked, require_finished_without_waiting
from .harness import detect_fail

pytestmark = pytest.mark.pg_concurrency


def test_t3g_gated_cancel_and_assign_of_the_same_shipment_never_assigns_after_cancelled(harness):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    s1, o1 = seeded.shipment_ids[0], seeded.order_ids[0]
    v1, d1 = str(seeded.vehicle_ids[0]), str(seeded.driver_ids[0])

    c = h.start_cancel("C", o1, hold=True)  # retiene las filas del Shipment y del Order, sin commit
    h.wait_gate(c)
    a = h.start("A", s1)
    require_blocked(h, a, c, "ASSIGN_NOT_BLOCKED_BY_CANCEL", "assign del mismo Shipment que se esta cancelando")
    assert h.state().shipments[str(s1)]["status"] == "pending"

    h.release(c)
    rc, ra = c.result(), a.result()

    final = h.state()
    status_s1 = final.shipments[str(s1)]["status"]
    if ra.created is True or status_s1 != "cancelled":
        detect_fail(
            "SHIPMENT_LOCK_MISSING",
            f"la asignacion sobrescribio la cancelacion: {ra.describe()}; estado final del Shipment: {status_s1}",
        )
    assert rc.status == 200, rc.describe()
    assert (ra.status, ra.created) == (200, False), ra.describe()
    assert ra.body["status"] == "cancelled"
    assert final.orders[str(o1)]["status"] == "cancelled"
    assert final.vehicles[v1]["status"] == "available" and final.drivers[d1]["status"] == "available"
    assert not final.violations(), final.violations()
    assert [e["status"] for e in h.events.events] == ["cancelled"], h.events.events  # ningun evento de asignacion
    h.verify_clean()


def test_t3g_gated_cancel_of_the_first_concurrent_with_assign_of_the_second(harness):
    h = harness
    seeded = h.seed(shipments=2, vehicles=2, drivers=2)
    s1, s2 = seeded.shipment_ids
    o1 = seeded.order_ids[0]

    c = h.start_cancel("C", o1, hold=True)  # S1 sigue pending (cancelacion sin confirmar)
    h.wait_gate(c)
    b = h.start("B", s2)
    rb = require_finished_without_waiting(h, b, c, "HEAD_QUERY_BLOCKED", "assign del segundo mientras se cancela el primero")
    assert rb.status == 409 and rb.created is None, rb.describe()  # S1 aun es el primero de la cola
    assert h.state().shipments[str(s2)]["status"] == "pending"

    h.release(c)
    assert c.result().status == 200
    retry = h.start("B2", s2).result()  # confirmada la cancelacion, S2 queda asignable
    assert (retry.status, retry.created) == (200, True), retry.describe()
    final = h.state()
    assert not final.violations(), final.violations()
    assert final.shipments[str(s1)]["status"] == "cancelled" and final.shipments[str(s2)]["status"] == "assigned"
    h.verify_clean()
