"""T3-I -- Shipment `pending` con datos de asignacion (inconsistencia), sobre PostgreSQL real.

vehicle_id, driver_id y assigned_at se fijan atomicamente junto con status=assigned y
estimated_delivery se fija en el momento de la asignacion: un Shipment `pending` con CUALQUIERA de
los cuatro no nulo es una inconsistencia de datos. `assign` responde 500 (nunca 200, ni con
assignment_created=false: no es idempotencia), sin modificar nada ni publicar eventos, aunque sea
el siguiente de la cola y haya recursos disponibles. El Shipment sigue `pending`, permanece en la
cola y los posteriores reciben 409 (FIFO no se relaja para saltarse una anomalia).
"""
import pytest

pytestmark = pytest.mark.pg_concurrency

FIELDS = ("vehicle_id", "driver_id", "assigned_at", "estimated_delivery")


@pytest.mark.parametrize("fields", [(f,) for f in FIELDS] + [FIELDS], ids=list(FIELDS) + ["los_cuatro"])
def test_t3i_pending_with_assignment_data_gets_500_without_changes_and_blocks_the_queue(harness, fields, caplog):
    h = harness
    seeded = h.seed(shipments=2, vehicles=2, drivers=2, anomalies={0: fields})
    s1, s2 = (str(s) for s in seeded.shipment_ids)
    before = h.state()

    with caplog.at_level("ERROR", logger="cargoflow.shipments"):
        r1 = h.start("A", s1).result()
    assert r1.status == 500 and r1.created is None and r1.error is None, r1.describe()
    assert s1 in caplog.text and all(f in caplog.text for f in fields)

    after = h.state()
    assert (after.shipments, after.vehicles, after.drivers, after.orders) == (
        before.shipments, before.vehicles, before.drivers, before.orders,
    ), "un 500 por inconsistencia no debe modificar nada"
    assert h.events.events == []

    r2 = h.start("B", s2).result()  # el posterior sigue detras de la anomalia
    assert r2.status == 409 and r2.created is None, r2.describe()
    again = h.state()
    assert (again.shipments, again.vehicles, again.drivers, again.orders) == (
        before.shipments, before.vehicles, before.drivers, before.orders,
    )
    assert h.events.events == []
    h.verify_clean()


def test_t3i_the_anomaly_is_checked_before_the_queue_position(harness):
    h = harness
    seeded = h.seed(shipments=2, vehicles=1, drivers=1, anomalies={1: ("estimated_delivery",)})
    s2 = seeded.shipment_ids[1]
    r = h.start("B", s2).result()  # S2 es inconsistente y NO es el primero: 500, no 409
    assert r.status == 500, r.describe()
    assert h.events.events == []
    h.verify_clean()
