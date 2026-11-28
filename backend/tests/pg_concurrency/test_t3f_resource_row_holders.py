"""T3-F -- filas de Vehicle/Driver retenidas por operaciones que NO toman el punto de serializacion.

Con el punto de serializacion, dos asignaciones nunca compiten entre si por Vehicle/Driver. Pero
SKIP LOCKED sigue siendo necesario: cancelar un envio, cambiar el estado de un vehiculo o de un
conductor y entregar un envio retienen filas de Vehicle/Driver SIN tomar el punto. Si `assign`
las ESPERARA (FOR UPDATE sin SKIP LOCKED, o escribiendolas sin haberlas bloqueado) mientras tiene
el punto, toda creacion de pedidos y toda asignacion quedarian detenidas detras de esa fila.

Un retenedor externo (`ExternalHolder`) mantiene FOR UPDATE sobre la fila del primer candidato.
`assign` debe TERMINAR SIN ESPERAR, saltar esa fila y tomar el siguiente candidato (o responder 400
si no hay ninguno: un 400 transitorio documentado, que el Cron reintenta en la pasada siguiente).

Codigo de deteccion: RESOURCE_HOLDER_BLOCKED -- `assign` espero a un retenedor de fila de
Vehicle/Driver (M1-V, M1-D: sin FOR UPDATE; M2: FOR UPDATE sin SKIP LOCKED).
"""
import pytest

from .fifo_checks import require_finished_without_waiting

pytestmark = pytest.mark.pg_concurrency

HELD = "assign espero una fila de recurso retenida por una operacion que no toma el punto"


def test_t3f_gated_vehicle_held_by_a_non_point_operation_is_skipped(harness):
    h = harness
    seeded = h.seed(shipments=1, vehicles=2, drivers=1)
    s1 = seeded.shipment_ids[0]
    v1, v2 = (str(v) for v in seeded.vehicle_ids)
    holder = h.new_holder("HV").hold_row("vehicles", v1)

    a = h.start("A", s1)
    ra = require_finished_without_waiting(h, a, holder, "RESOURCE_HOLDER_BLOCKED", HELD)

    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert ra.body["vehicle_id"] == v2, "debio saltar V1 (retenido) y tomar V2"
    assert ra.body["driver_id"] == str(seeded.driver_ids[0])
    holder.release()
    final = h.state()
    assert not final.violations(), final.violations()
    assert final.vehicles[v1]["status"] == "available" and final.vehicles[v2]["status"] == "in_use"
    h.verify_clean()


def test_t3f_gated_driver_held_by_a_non_point_operation_is_skipped(harness):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=2)
    s1 = seeded.shipment_ids[0]
    d1, d2 = (str(d) for d in seeded.driver_ids)
    holder = h.new_holder("HD").hold_row("drivers", d1)

    a = h.start("A", s1)
    ra = require_finished_without_waiting(h, a, holder, "RESOURCE_HOLDER_BLOCKED", HELD)

    assert (ra.status, ra.created) == (200, True), ra.describe()
    assert ra.body["driver_id"] == d2, "debio saltar D1 (retenido) y tomar D2"
    holder.release()
    final = h.state()
    assert not final.violations(), final.violations()
    assert final.drivers[d1]["status"] == "available" and final.drivers[d2]["status"] == "busy"
    h.verify_clean()


def test_t3f_gated_the_only_vehicle_held_gives_a_transient_400_without_waiting_and_the_retry_succeeds(harness):
    h = harness
    seeded = h.seed(shipments=1, vehicles=1, drivers=1)
    s1 = seeded.shipment_ids[0]
    holder = h.new_holder("HV").hold_row("vehicles", seeded.vehicle_ids[0])

    a = h.start("A", s1)
    ra = require_finished_without_waiting(h, a, holder, "RESOURCE_HOLDER_BLOCKED", HELD)
    assert ra.status == 400 and "vehiculos" in (ra.detail or "").lower(), ra.describe()
    assert h.state().shipments[str(s1)]["status"] == "pending"

    holder.release()
    retry = h.start("A2", s1).result()  # la pasada siguiente del Cron
    assert (retry.status, retry.created) == (200, True), retry.describe()
    assert not h.state().violations()
    h.verify_clean()
