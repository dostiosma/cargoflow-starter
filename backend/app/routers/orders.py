import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, require_admin_identity
from app.events import publish_shipment_status_changed
from app.fifo import (
    FIFO_FAILURES,
    acquire_queue_point,
    next_order_created_at,
    to_internal_error,
)
from app.models import Order, OrderStatus, Shipment, User
from app.n8n_client import notify_order_created
from app.schemas import OrderCreate, OrderOut, OrderStatusUpdate
from app.shipment_lifecycle import apply_terminal_state

router = APIRouter(prefix="/api/orders", tags=["orders"])
logger = logging.getLogger("cargoflow.orders")


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: OrderCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_identity),
):
    try:
        # Punto de serializacion de la cola FIFO (seccion 6 del master spec): lo PRIMERO, antes de
        # cualquier insercion o bloqueo de fila. created_at se genera despues de adquirirlo, con una
        # sentencia posterior; con autoflush=False no hay nada pendiente que el calculo adelante.
        acquire_queue_point(db)
        created_at = next_order_created_at(db)
        order = Order(
            customer_name=payload.customer_name,
            origin_address=payload.origin_address,
            destination_address=payload.destination_address,
            priority=payload.priority,
            created_at=created_at,
        )
        db.add(order)
        db.flush()  # asigna order.id sin cerrar la transaccion
        shipment = Shipment(order_id=order.id)  # status=pending por default del modelo
        db.add(shipment)
        db.flush()  # asigna shipment.id sin cerrar la transaccion
        # Se guardan antes del commit: despues del commit los atributos expiran.
        order_id, shipment_id = order.id, shipment.id
        db.commit()  # un solo commit: Order y Shipment en la misma transaccion (D1)
    except FIFO_FAILURES as exc:
        # Limite agotado, sesion terminada o configuracion FIFO incompleta: rollback, sin pedido y
        # sin aviso a n8n (el aviso solo se programa tras un commit exitoso), respuesta 500.
        raise to_internal_error(db, exc, "POST /api/orders") from exc
    db.refresh(order)
    # Aviso a n8n (seccion 9 del master spec). SOLO se programa cuando commit y
    # refresh ya terminaron bien: si cualquiera de los dos lanza, esta linea no se
    # ejecuta. La tarea corre despues de enviar la respuesta, recibe solo ids
    # (nunca la sesion de base de datos) y sus fallos no afectan al 201 ni al
    # pedido ya confirmado.
    background_tasks.add_task(notify_order_created, order_id, shipment_id)
    return order


@router.get("", response_model=list[OrderOut])
def list_orders(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_identity),
):
    return db.query(Order).order_by(Order.created_at.desc()).all()


@router.get("/{order_id}", response_model=OrderOut)
def get_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_identity),
):
    order = db.query(Order).filter(Order.id == order_id).first()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido no encontrado")
    return order


# Estados del Shipment desde los que se puede cancelar (seccion 6 del master
# spec): pending / assigned / in_transit -> cancelled. `delivered` y `cancelled`
# son terminales y no se cancelan.
CANCELLABLE_SHIPMENT_STATES = {
    OrderStatus.pending,
    OrderStatus.assigned,
    OrderStatus.in_transit,
}

# Campos que la asignacion fija a la vez (seccion 6 del master spec): un Shipment `pending` debe
# tenerlos todos nulos. Si no, hay una inconsistencia de datos y cancelarlo liberaria recursos que
# podrian estar en uso por otro Shipment activo.
PENDING_ASSIGNMENT_FIELDS = ("vehicle_id", "driver_id", "assigned_at", "estimated_delivery")

# Detalle generico y estable de la respuesta 500 por inconsistencia: no expone ids ni campos
# (eso va solo al log) y no forma parte del contrato (seccion 7).
PENDING_ANOMALY_DETAIL = (
    "Inconsistencia interna de datos en el envio del pedido; requiere investigacion manual"
)


@router.patch("/{order_id}/status", response_model=OrderOut)
def update_order_status(
    order_id: uuid.UUID,
    payload: OrderStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_identity),
):
    """Cancelacion administrativa (seccion 6 y 7 del master spec).

    Este endpoint solo acepta `{"status": "cancelled"}`: el progreso operacional
    (assigned -> in_transit -> delivered) lo controla el Shipment, no el Order.
    La cancelacion se propaga al Shipment y libera los recursos asignados dentro
    de la misma transaccion.
    """
    # Orden de locks: Shipment -> Order -> Vehicle/Driver. El Shipment se
    # bloquea primero (es la fuente de verdad y el mismo orden que usan
    # assign_shipment y update_shipment_status), asi que no se busca primero el
    # Order con lock: invertir el orden podria producir un deadlock.
    shipment = (
        db.query(Shipment)
        .filter(Shipment.order_id == order_id)
        .with_for_update()
        .first()
    )
    if shipment is None:
        order_exists = db.query(Order.id).filter(Order.id == order_id).first() is not None
        if not order_exists:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido no encontrado")
        # El spec garantiza 1 Order = 1 Shipment (D1/D2): un Order sin Shipment es
        # una inconsistencia de datos. No se modifica nada.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El pedido no tiene un envio asociado",
        )

    if payload.status != OrderStatus.cancelled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Este endpoint solo permite cancelar (status=cancelled)",
        )

    # El Shipment es la fuente de verdad para decidir si la cancelacion es valida.
    if shipment.status not in CANCELLABLE_SHIPMENT_STATES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No se puede cancelar un envio en estado {shipment.status.value}",
        )

    # Un Shipment `pending` no debe tener datos de asignacion (seccion 6, «Cancelacion de un
    # Shipment pending»). Se comprueba con la fila ya bloqueada, ANTES de bloquear el Order y de
    # invocar apply_terminal_state(): ese metodo liberaria el Vehicle y el Driver referenciados, que
    # podrian estar en uso por otro Shipment activo. Solo aplica a `pending`: en assigned e
    # in_transit esos campos son validos y su cancelacion no cambia.
    if shipment.status == OrderStatus.pending:
        inconsistent_fields = [
            name for name in PENDING_ASSIGNMENT_FIELDS if getattr(shipment, name) is not None
        ]
        if inconsistent_fields:
            # No se repara nada: se registra y se revierte (libera el lock del Shipment ya).
            logger.error(
                "Inconsistencia al cancelar: el shipment %s esta pending con campos de asignacion "
                "no nulos: %s. No se modifico nada; requiere investigacion y reparacion manual.",
                shipment.id,
                ", ".join(inconsistent_fields),
            )
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=PENDING_ANOMALY_DETAIL,
            )

    # Segundo lock, siempre despues del Shipment. Vehicle y Driver se bloquean
    # implicitamente con su UPDATE al hacer flush, ya con ambos locks tomados.
    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()

    # Estado terminal: libera exclusivamente el Vehicle/Driver referenciados por
    # este shipment, fija actual_delivery y resetea delay_risk_score.
    apply_terminal_state(shipment, OrderStatus.cancelled, db)
    order.status = OrderStatus.cancelled

    db.commit()  # un solo commit: Shipment, Order, Vehicle y Driver
    db.refresh(order)
    # El evento se publica solo despues del commit (seccion 8). Se usa el id del
    # Shipment, no el del Order de la URL.
    publish_shipment_status_changed(shipment.id, OrderStatus.cancelled)
    return order
