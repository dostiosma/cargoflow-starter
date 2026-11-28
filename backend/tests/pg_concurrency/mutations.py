"""Definicion de las mutaciones M1-V, M1-D, M2, M3 (reorientadas) y M4-M7 (nuevas); solo biblioteca estandar.

Cada mutacion es una lista de sustituciones EXACTAS (el texto a reemplazar debe
aparecer exactamente una vez; si el codigo de produccion cambia y el ancla ya no
coincide, el runner aborta en vez de "no mutar nada" en silencio).

Las mutaciones NUNCA se aplican al repositorio: mutation_runner.py las aplica sobre
una COPIA desechable de backend/ fuera del arbol del repo.

Para cada mutacion se declara:
  must_fail  -> {prueba: codigo}: la prueba debe FALLAR y su mensaje debe contener
                `[CF-DETECT:<codigo>]` (fallar "por la razon esperada").
  must_pass  -> el resto de las pruebas seleccionadas: deben seguir PASANDO (se calcula como
                `ALL_SELECTED - must_fail`, asi que cualquier otro fallo es una discrepancia).

Con el punto de serializacion de la cola FIFO (spec secciones 6 y 14) dos asignaciones nunca
compiten entre si por Vehicle/Driver ni por la misma fila de Shipment, asi que las mutaciones que
antes se detectaban con dos asignaciones concurrentes (M1-V, M1-D, M2 con T3-D/T3-E y M3 con T3-C)
son EQUIVALENTES en ese escenario. Se detectan ahora con operaciones que NO toman el punto:
  * M1-V, M1-D, M2 -> un retenedor externo de la fila de un Vehicle/Driver (T3-F).
  * M3             -> la carrera cancelacion-asignacion del MISMO Shipment (T3-G). T3-C ya no la detecta.
  * M4, M5         -> quitar el punto de assign / de create_order (T3-D, T3-E, T3-H).
  * M6, M7         -> created_at con now() / calculado antes de adquirir el punto (T3-H).
"""
from dataclasses import dataclass, field

TARGET = "app/routers/shipments.py"  # destino por defecto de una mutacion
TARGET_ORDERS = "app/routers/orders.py"
TARGET_FIFO = "app/fifo.py"

# ---- pruebas deterministas seleccionadas bajo mutacion (nombres exactos de junit, con su id) -----
T3C = "test_t3c_gated_same_shipment_second_request_waits_then_is_idempotent"

_D = "test_t3d_gated_"
T3D_BOTH = _D + "a_first_with_resources_for_both_b_is_also_assigned_after_waiting"
T3D_ONE = (
    _D + "a_first_with_resources_for_one_b_gets_400_and_stays_pending[T3-D_1vehiculo_1conductor]",
    _D + "a_first_with_resources_for_one_b_gets_400_and_stays_pending[T3-D-b_2vehiculos_1conductor]",
)
T3D_NONE = (
    _D + "a_first_without_resources_a_gets_400_and_b_gets_409[sin_vehiculos]",
    _D + "a_first_without_resources_a_gets_400_and_b_gets_409[sin_conductores]",
)
T3D_BFIRST = (
    _D + "b_first_gets_409_and_a_is_assigned_after[recursos_para_uno]",
    _D + "b_first_gets_409_and_a_is_assigned_after[recursos_para_ambos]",
)
T3E = "test_t3e_gated_two_shipments_one_vehicle_two_drivers"

T3F_V = "test_t3f_gated_vehicle_held_by_a_non_point_operation_is_skipped"
T3F_D = "test_t3f_gated_driver_held_by_a_non_point_operation_is_skipped"
T3F_ONLY = "test_t3f_gated_the_only_vehicle_held_gives_a_transient_400_without_waiting_and_the_retry_succeeds"

T3G_SAME = "test_t3g_gated_cancel_and_assign_of_the_same_shipment_never_assigns_after_cancelled"
T3G_DIFF = "test_t3g_gated_cancel_of_the_first_concurrent_with_assign_of_the_second"

T3H_CLOCK = "test_t3h_gated_created_at_is_the_statement_clock_not_the_transaction_start"
T3H_UTC = "test_t3h_gated_created_at_is_explicit_utc_with_a_non_utc_session"
T3H_FUTURE = "test_t3h_gated_a_creation_waits_for_the_point_and_chains_after_a_future_max"
T3H_ASSIGN_WAIT = "test_t3h_gated_assignments_wait_for_an_uncommitted_creation_and_the_new_shipment_goes_last"

CONTROLS = (
    "test_positive_control_sequential_assign_then_idempotent_repeat",
    "test_positive_control_two_shipments_two_resource_pairs",
    "test_environment_isolation_is_read_committed",
    "test_environment_sentinel_role_and_database",
    "test_environment_instruments_detect_idle_in_transaction",
    "test_environment_instruments_detect_lock_wait_and_skip_locked",
    "test_environment_transaction_timeout_exists_only_from_postgresql_17",
    "test_environment_orders_created_at_column_is_timestamp_6_not_null_and_without_default",
)

GATED = (
    (T3C, T3D_BOTH, T3E, T3F_V, T3F_D, T3F_ONLY, T3G_SAME, T3G_DIFF, T3H_CLOCK, T3H_UTC, T3H_FUTURE, T3H_ASSIGN_WAIT)
    + T3D_ONE + T3D_NONE + T3D_BFIRST
)
ALL_SELECTED = GATED + CONTROLS

# Seleccion `-k` para las corridas bajo mutacion: deterministas + controles.
SELECTION_K = "gated or positive_control or environment"

VEHICLE_SKIP = "        vehicle_query = vehicle_query.with_for_update(skip_locked=True)\n"
DRIVER_SKIP = "        driver_query = driver_query.with_for_update(skip_locked=True)\n"

SHIPMENT_LOCK_ANCHOR = (
    "    shipment = (\n"
    "        db.query(Shipment)\n"
    "        .filter(Shipment.id == shipment_id)\n"
    "        .populate_existing()\n"
    "        .with_for_update()\n"
    "        .first()\n"
    "    )\n"
)

ASSIGN_POINT_ANCHOR = "    acquire_queue_point(db)\n\n    # 1) Bloquear la propia fila del Shipment"
CREATE_POINT_ANCHOR = "        acquire_queue_point(db)\n        created_at = next_order_created_at(db)\n"
CREATED_AT_CLOCK_ANCHOR = "clock_timestamp() AT TIME ZONE 'UTC'"


@dataclass(frozen=True)
class Mutation:
    id: str
    title: str
    edits: tuple
    must_fail: dict
    must_pass: tuple
    requires_baseline: tuple = field(default_factory=tuple)
    target: str = TARGET


def _fails(code, *tests):
    return {t: code for t in tests}


def _rest(fails):
    return tuple(t for t in ALL_SELECTED if t not in fails)


_M1V = _fails("RESOURCE_HOLDER_BLOCKED", T3F_V, T3F_ONLY)
_M1D = _fails("RESOURCE_HOLDER_BLOCKED", T3F_D)
_M2 = _fails("RESOURCE_HOLDER_BLOCKED", T3F_V, T3F_D, T3F_ONLY)
_M3 = _fails("SHIPMENT_LOCK_MISSING", T3G_SAME)
_M4 = _fails("POINT_MISSING", T3D_BOTH, T3E, T3H_ASSIGN_WAIT, *T3D_ONE, *T3D_NONE, *T3D_BFIRST)
_M5 = _fails("POINT_MISSING", T3H_FUTURE, T3H_ASSIGN_WAIT)
_M6 = _fails("CREATED_AT_NOT_STATEMENT_CLOCK", T3H_CLOCK)
_M7 = _fails("CREATED_AT_BEFORE_POINT", T3H_FUTURE)

MUTATIONS = (
    Mutation(
        id="M1-V",
        title="eliminar el bloqueo SKIP LOCKED del Vehicle (la fila retenida por otra operacion NO se salta)",
        edits=((VEHICLE_SKIP, "        pass  # MUTACION M1-V: sin SKIP LOCKED sobre Vehicle\n"),),
        must_fail=_M1V,
        must_pass=_rest(_M1V),
    ),
    Mutation(
        id="M1-D",
        title="eliminar el bloqueo SKIP LOCKED del Driver (la fila retenida por otra operacion NO se salta)",
        edits=((DRIVER_SKIP, "        pass  # MUTACION M1-D: sin SKIP LOCKED sobre Driver\n"),),
        must_fail=_M1D,
        must_pass=_rest(_M1D),
    ),
    Mutation(
        id="M2",
        title="reemplazar SKIP LOCKED por bloqueo normal (Vehicle y Driver)",
        edits=(
            (VEHICLE_SKIP, "        vehicle_query = vehicle_query.with_for_update()  # MUTACION M2\n"),
            (DRIVER_SKIP, "        driver_query = driver_query.with_for_update()  # MUTACION M2\n"),
        ),
        must_fail=_M2,
        must_pass=_rest(_M2),
        # M2 solo es interpretable bajo READ COMMITTED (ver test_environment).
        requires_baseline=("test_environment_isolation_is_read_committed",),
    ),
    Mutation(
        id="M3",
        title="eliminar el bloqueo FOR UPDATE del Shipment en assign",
        edits=(
            (
                SHIPMENT_LOCK_ANCHOR,
                "    # MUTACION M3: sin FOR UPDATE sobre el Shipment\n"
                "    shipment = (\n"
                "        db.query(Shipment)\n"
                "        .filter(Shipment.id == shipment_id)\n"
                "        .populate_existing()\n"
                "        .first()\n"
                "    )\n",
            ),
        ),
        must_fail=_M3,
        must_pass=_rest(_M3),  # incluye T3-C: con el punto, dos asignaciones del mismo Shipment son equivalentes
    ),
    Mutation(
        id="M4",
        title="eliminar el punto de serializacion de assign",
        edits=((ASSIGN_POINT_ANCHOR, "    # MUTACION M4: sin punto de serializacion\n\n    # 1) Bloquear la propia fila del Shipment"),),
        must_fail=_M4,
        must_pass=_rest(_M4),
    ),
    Mutation(
        id="M5",
        title="eliminar el punto de serializacion de create_order",
        edits=((CREATE_POINT_ANCHOR, "        created_at = next_order_created_at(db)  # MUTACION M5: sin punto de serializacion\n"),),
        must_fail=_M5,
        must_pass=_rest(_M5),
        target=TARGET_ORDERS,
    ),
    Mutation(
        id="M6",
        title="generar created_at con now() (inicio de la transaccion) en lugar de clock_timestamp()",
        edits=((CREATED_AT_CLOCK_ANCHOR, "now() AT TIME ZONE 'UTC'"),),
        must_fail=_M6,
        must_pass=_rest(_M6),
        target=TARGET_FIFO,
    ),
    Mutation(
        id="M7",
        title="calcular created_at ANTES de adquirir el punto de serializacion",
        edits=(
            (
                CREATE_POINT_ANCHOR,
                "        created_at = next_order_created_at(db)  # MUTACION M7: antes del punto\n"
                "        acquire_queue_point(db)\n",
            ),
        ),
        must_fail=_M7,
        must_pass=_rest(_M7),
        target=TARGET_ORDERS,
    ),
)


class MutationError(Exception):
    pass


def apply_edits(source: str, mutation: Mutation) -> str:
    for old, new in mutation.edits:
        count = source.count(old)
        if count != 1:
            raise MutationError(
                f"{mutation.id}: el ancla aparece {count} veces (se exige exactamente 1); "
                "el codigo de produccion cambio y la mutacion debe revisarse"
            )
        source = source.replace(old, new)
    return source
