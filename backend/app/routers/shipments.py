import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import (
    N8NServicePrincipal,
    get_current_user,
    require_admin_or_service_identity,
    require_service_identity,
)
from app.events import publish_shipment_risk_alert, publish_shipment_status_changed
from app.fifo import FIFO_FAILURES, FIFO_INTERNAL_ERROR_DETAIL, acquire_queue_point, to_internal_error
from app.models import Driver, Order, OrderPriority, OrderStatus, Shipment, User, UserRole
from app.schemas import ShipmentListOut, ShipmentOut, ShipmentRiskUpdate, ShipmentStatusUpdate
from app.shipment_lifecycle import apply_terminal_state

router = APIRouter(prefix="/api/shipments", tags=["shipments"])
logger = logging.getLogger("cargoflow.shipments")

# Estados que la identidad de servicio puede consultar en GET /api/shipments (seccion 10.2).
# Cualquier otro estado valido, o la ausencia del parametro, es 403 para el servicio; el admin no
# tiene limite.
SERVICE_LIST_STATUSES = frozenset({OrderStatus.pending, OrderStatus.in_transit})


def _reject_repeated_status(request: Request) -> None:
    """422 si `status` aparece mas de una vez en la query (seccion 7), sean cuales sean sus valores.

    Con un parametro escalar FastAPI conserva en silencio uno solo de los valores repetidos (el
    ultimo), asi que la repeticion se detecta en la query cruda. El error sigue el formato de
    validacion de FastAPI y conserva loc=["query", "status"], el mismo que un valor invalido.
    """
    values = request.query_params.getlist("status")
    if len(values) > 1:
        raise RequestValidationError(
            [
                {
                    "type": "too_many_values",
                    "loc": ["query", "status"],
                    "msg": "El parametro status debe aparecer una sola vez",
                    "input": values,
                }
            ]
        )


def _to_list_out(shipment: Shipment, priority: OrderPriority) -> ShipmentListOut:
    """Elemento de GET /api/shipments: los ocho campos de ShipmentOut mas assigned_at y priority.

    `priority` procede de Order.priority (se consulta junto con el Shipment, sin N+1) y
    `assigned_at` de Shipment.assigned_at. ShipmentListOut es un esquema independiente y sin
    from_attributes, asi que cada campo se asigna de forma explicita: Shipment no tiene atributo
    `priority`.
    """
    return ShipmentListOut(
        id=shipment.id,
        order_id=shipment.order_id,
        vehicle_id=shipment.vehicle_id,
        driver_id=shipment.driver_id,
        estimated_delivery=shipment.estimated_delivery,
        actual_delivery=shipment.actual_delivery,
        status=shipment.status,
        delay_risk_score=shipment.delay_risk_score,
        assigned_at=shipment.assigned_at,
        priority=priority,
    )


@router.get("", response_model=list[ShipmentListOut])
def list_shipments(
    request: Request,
    status_filter: OrderStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    identity: User | N8NServicePrincipal = Depends(require_admin_or_service_identity),
):
    """Lista los envios; `?status=` filtra por Shipment.status (secciones 7 y 9 del master spec).

    Ruta doble (seccion 10.4): la consulta un admin (JWT) o la identidad de servicio de n8n
    (X-N8N-API-Key); un usuario driver recibe 403 (ver require_admin_or_service_identity). El admin
    consulta sin filtro o con cualquier estado; el servicio, exclusivamente con status=pending o
    status=in_transit (sin filtro o con otro estado, 403).

    Acepta un unico valor del enum de estados. Sin filtro devuelve todos, y sin
    coincidencias devuelve []. Un valor invalido (mayusculas, espacios o vacio incluidos) lo
    rechaza FastAPI con 422, y un `status` repetido tambien (_reject_repeated_status); ningun
    valor se normaliza. Ese 422 precede al 403 del servicio. El parametro interno se llama
    status_filter para no tapar el modulo `status` importado de FastAPI.

    Responde list[ShipmentListOut] (seccion 7, «GET /api/shipments — respuesta»): los campos de
    ShipmentOut mas `assigned_at` (Shipment.assigned_at) y `priority` (Order.priority).
    """
    _reject_repeated_status(request)
    if isinstance(identity, N8NServicePrincipal) and status_filter not in SERVICE_LIST_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "La identidad de servicio solo puede consultar envios con status pending "
                "o in_transit"
            ),
        )
    query = db.query(Shipment, Order.priority).join(Order, Order.id == Shipment.order_id)
    if status_filter is not None:
        # Shipment es la fuente de verdad del estado operacional (seccion 6)
        query = query.filter(Shipment.status == status_filter)
    # Orden de la cola FIFO (seccion 7, «Orden de GET /api/shipments»): orders.created_at ASC y,
    # a igualdad, shipments.id ASC. El Cron procesa esta lista en este orden.
    rows = query.order_by(Order.created_at.asc(), Shipment.id.asc()).all()
    return [_to_list_out(shipment, priority) for shipment, priority in rows]


# Un unico 403 para el detalle de un envio (seccion 10.2): el mismo texto, sin cabeceras propias, para un
# envio ajeno, un envio inexistente y un usuario driver sin Driver asociado. Un driver no puede
# distinguir entre ellos, asi que la ruta no le revela si un id existe.
SHIPMENT_DETAIL_FORBIDDEN_DETAIL = "No tiene permiso para consultar este envio"


def _shipment_detail_forbidden() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=SHIPMENT_DETAIL_FORBIDDEN_DETAIL,
    )


@router.get("/{shipment_id}", response_model=ShipmentOut)
def get_shipment(
    shipment_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detalle de un envio (secciones 7, 10.2 y 10.4 del master spec).

    Ruta humana (seccion 10.4): usa get_current_user, que solo lee `Authorization`; la API key de
    servicio se ignora siempre, tambien con un JWT presente, y esta ruta no es de las cuatro
    operaciones de la identidad de servicio (seccion 10.2). Credencial ausente o invalida: 401
    (dependencia). Despues, por rol:

    - admin: consulta cualquier Shipment; si no existe, 404.
    - driver: solo los suyos. La propiedad se comprueba antes de la existencia (seccion 10.4,
      punto 5): un envio ajeno, uno inexistente y un driver sin Driver asociado dan el mismo 403, y
      el 404 solo lo ve un admin.
    - cualquier otro rol: 403 (lista de permitidos: la ruta falla cerrada).

    La propiedad la fija Shipment.driver_id == Driver.id del usuario (Driver.user_id), sin limitar
    por estado ni por dia operativo: un envio terminado de otro dia sigue siendo del conductor.
    """
    if current_user.role == UserRole.admin:
        shipment = db.query(Shipment).filter(Shipment.id == shipment_id).first()
        if shipment is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Envio no encontrado")
        return shipment

    if current_user.role == UserRole.driver:
        # drivers.user_id es UNIQUE (seccion 6): scalar() da None sin Driver asociado y falla en voz
        # alta si hubiera mas de una fila, en lugar de elegir una en silencio.
        own_driver_id = db.query(Driver.id).filter(Driver.user_id == current_user.id).scalar()
        # Guarda explicita: un Shipment pending tiene driver_id NULL y un driver sin Driver tiene
        # own_driver_id None. Sin esta guarda ambos "coincidirian" (en Python `None == None` y, en
        # SQLAlchemy, `driver_id == None` se emite como `IS NULL`) y se concederia acceso a todos los
        # envios sin asignar; con ella, un driver sin Driver no consulta ningun envio.
        if own_driver_id is None:
            raise _shipment_detail_forbidden()
        # Propiedad y existencia en una sola consulta: sin fila no se sabe (ni se dice) cual de las
        # dos fallo. Aqui own_driver_id ya no es None, asi que `driver_id = <uuid>` nunca coincide con
        # el NULL de un Shipment sin asignar.
        shipment = (
            db.query(Shipment)
            .filter(Shipment.id == shipment_id, Shipment.driver_id == own_driver_id)
            .first()
        )
        if shipment is None:
            raise _shipment_detail_forbidden()
        return shipment

    raise _shipment_detail_forbidden()


# Unicas transiciones que este endpoint permite (seccion 6 del master spec):
#   assigned -> in_transit -> delivered
# Cualquier otra combinacion se rechaza con 400, incluido `cancelled`: la
# cancelacion no se hace por este endpoint.
VALID_SHIPMENT_TRANSITIONS = {
    OrderStatus.assigned: OrderStatus.in_transit,
    OrderStatus.in_transit: OrderStatus.delivered,
}


# Un unico 403 para actualizar el estado de un envio (seccion 7, «PATCH /api/shipments/{id}/status —
# autorizacion y respuestas»): el mismo codigo, texto y cabeceras para un envio ajeno, un envio
# inexistente, un Shipment pending sin conductor, un usuario driver sin Driver asociado y un rol que
# no es admin ni driver. Quien lo recibe no puede distinguir entre ellos.
SHIPMENT_STATUS_FORBIDDEN_DETAIL = "No tiene permiso para actualizar este envio"


def _shipment_status_forbidden() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=SHIPMENT_STATUS_FORBIDDEN_DETAIL,
    )


@router.patch("/{shipment_id}/status", response_model=ShipmentOut)
def update_shipment_status(
    shipment_id: uuid.UUID,
    payload: ShipmentStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Actualiza el estado de un envio (secciones 6, 7, 10.2 y 10.4 del master spec).

    Ruta humana (seccion 10.4): usa get_current_user, que solo lee `Authorization`; la API key de
    servicio se ignora siempre (sola: 401; junto a un JWT se evalua solo el JWT) y esta ruta no es
    de las cuatro operaciones de la identidad de servicio (seccion 10.2). Orden de resolucion:

    1. Credencial ausente o invalida: 401 (dependencia).
    2. Autorizacion por rol (lista de permitidos), ANTES de consultar la existencia del envio:
       - admin: cualquier Shipment.
       - driver: solo los suyos (Shipment.driver_id == Driver.id de su usuario). Un envio ajeno, uno
         inexistente, un Shipment pending (driver_id NULL) y un driver sin Driver asociado dan el
         mismo 403: el driver nunca averigua si un envio ajeno existe ni en que estado esta.
       - cualquier otro rol: 403, sin heredar permisos de admin.
    3. Shipment inexistente: 404 (solo lo ve un admin).
    4. Transicion no valida: 400. Solo assigned -> in_transit e in_transit -> delivered.
    5. Transicion valida: 200 con ShipmentOut.

    Un 403 no bloquea la fila del Shipment ni revela su existencia o estado.
    Para un driver con Driver asociado se comprueba la propiedad mediante una lectura sin bloqueo.
    La propiedad no depende del estado: la fija driver_id, que solo se escribe una vez, al asignar.
    """
    if current_user.role == UserRole.admin:
        is_admin = True
    elif current_user.role == UserRole.driver:
        is_admin = False
        # drivers.user_id es UNIQUE (seccion 6): scalar() da None sin Driver asociado y falla en voz
        # alta si hubiera mas de una fila, en lugar de elegir una en silencio.
        own_driver_id = db.query(Driver.id).filter(Driver.user_id == current_user.id).scalar()
        # Guarda explicita (igual que en el detalle): un Shipment pending tiene driver_id NULL y un
        # driver sin Driver tiene own_driver_id None; sin ella ambos «coincidirian» (`driver_id ==
        # None` se emite como `IS NULL`) y se concederia acceso a todos los envios sin asignar.
        if own_driver_id is None:
            raise _shipment_status_forbidden()
        # Propiedad y existencia en una sola consulta, SIN bloqueo: sin fila no se sabe (ni se dice)
        # cual de las dos fallo. Un 403 nunca toma el bloqueo de un envio ajeno, asi que un driver
        # tampoco puede retener ni observar por latencia la fila de un envio que no es suyo.
        owned = (
            db.query(Shipment.id)
            .filter(Shipment.id == shipment_id, Shipment.driver_id == own_driver_id)
            .first()
        )
        if owned is None:
            raise _shipment_status_forbidden()
    else:
        raise _shipment_status_forbidden()

    # Decision de implementacion (no es un requisito textual del Spec):
    # bloquear la fila del Shipment antes de validar la transicion, con el
    # mismo patron que assign_shipment (Block 4). Asi, dos PATCH concurrentes
    # sobre el mismo shipment no validan ambos contra el mismo estado de
    # partida: el segundo espera, relee el estado ya actualizado y se valida
    # contra ese. La comprobacion de propiedad anterior no altera este
    # bloqueo ni el orden de bloqueos de la seccion 6.
    shipment = (
        db.query(Shipment)
        .filter(Shipment.id == shipment_id)
        .with_for_update()
        .first()
    )
    if shipment is None:
        # Un admin ve el 404. Un driver solo llega aqui con un envio que acaba de comprobarse como
        # suyo (los Shipment no se eliminan), pero si ocurriera no se le revela la inexistencia.
        if not is_admin:
            raise _shipment_status_forbidden()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Envio no encontrado")

    if VALID_SHIPMENT_TRANSITIONS.get(shipment.status) != payload.status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Transicion invalida: {shipment.status.value} -> {payload.status.value}",
        )

    if payload.status == OrderStatus.delivered:
        # Estado terminal: libera exclusivamente el Vehicle/Driver referenciados
        # por este shipment, fija actual_delivery y resetea delay_risk_score.
        apply_terminal_state(shipment, OrderStatus.delivered, db)
    else:
        shipment.status = payload.status

    # Los cambios operacionales del Shipment se reflejan en Order.status.
    shipment.order.status = shipment.status

    db.commit()
    db.refresh(shipment)
    publish_shipment_status_changed(shipment.id, shipment.status)
    return shipment


# Umbral de alerta de riesgo (secciones 6, 8 y 9 del master spec): el evento
# risk_alert se publica solo cuando delay_risk_score es ESTRICTAMENTE mayor.
RISK_ALERT_THRESHOLD = 0.7


@router.patch("/{shipment_id}/risk", response_model=ShipmentOut)
def update_shipment_risk(
    shipment_id: uuid.UUID,
    payload: ShipmentRiskUpdate,
    db: Session = Depends(get_db),
    n8n_service: N8NServicePrincipal = Depends(require_service_identity),
):
    """Persiste delay_risk_score calculado por n8n (secciones 6, 7 y 9 del master spec).

    Ruta de servicio (seccion 10.4): solo la identidad de servicio de n8n (X-N8N-API-Key)
    llega al cuerpo; una identidad humana valida recibe 403 y las credenciales ausentes,
    invalidas o ambiguas, 401 (ver require_service_identity).

    Solo se actualiza con el Shipment en `in_transit`; en cualquier otro estado
    responde 400. El rango 0-1 (extremos incluidos) lo valida ShipmentRiskUpdate:
    un body invalido o un valor fuera de rango responde 422 antes de llegar aqui.
    """
    # Decision de implementacion (no es un requisito textual del Spec): bloquear
    # la fila del Shipment antes de validar el estado, con el mismo patron que
    # update_shipment_status y assign_shipment. Asi un PATCH concurrente a
    # delivered/cancelled no deja un score no nulo en un shipment que ya es
    # terminal (seccion 6: delay_risk_score vuelve a null).
    shipment = (
        db.query(Shipment)
        .filter(Shipment.id == shipment_id)
        .with_for_update()
        .first()
    )
    if shipment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Envio no encontrado")

    if shipment.status != OrderStatus.in_transit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Solo se puede actualizar el riesgo de un envio en in_transit "
                f"(estado actual: {shipment.status.value})"
            ),
        )

    shipment.delay_risk_score = payload.delay_risk_score

    db.commit()
    db.refresh(shipment)

    # Primero commit, despues evento: nunca se publica un risk_alert sobre un
    # cambio que no quedo persistido (seccion 8). Un fallo de Redis lo absorbe
    # events.py y no afecta a esta respuesta.
    if shipment.delay_risk_score > RISK_ALERT_THRESHOLD:
        publish_shipment_risk_alert(shipment.id, shipment.delay_risk_score)
    return shipment


from datetime import datetime, timedelta, timezone

from app.models import Driver, Vehicle, VehicleStatus, DriverStatus, OrderStatus
from app.schemas import ShipmentAssignResponse


@router.post("/{shipment_id}/assign", response_model=ShipmentAssignResponse)
def assign_shipment(
    shipment_id: uuid.UUID,
    db: Session = Depends(get_db),
    identity: User | N8NServicePrincipal = Depends(require_admin_or_service_identity),
):
    """Asigna vehiculo y conductor respetando la cola FIFO estricta (secciones 6 y 7 del spec).

    Ruta doble (seccion 10.4): la ejecuta un admin (JWT) o la identidad de servicio de n8n
    (X-N8N-API-Key); un usuario driver recibe 403 (ver require_admin_or_service_identity).

    Orden de resolucion: 401/403 (dependencias), 404, idempotencia (200, assignment_created=false),
    inconsistencia de datos (500), posicion en la cola (409), recursos (400), asignacion (200).
    """
    try:
        return _assign_locked(shipment_id, db)
    except FIFO_FAILURES as exc:
        # Limite de espera o de duracion agotado, sesion terminada o configuracion FIFO incompleta.
        raise to_internal_error(db, exc, "POST /api/shipments/{id}/assign") from exc


def _assign_locked(shipment_id: uuid.UUID, db: Session):
    # 0) Punto de serializacion de la cola: LO PRIMERO, antes de cualquier consulta de Shipment,
    # Order, Vehicle o Driver (la dependencia de autenticacion solo lee el usuario del JWT, o nada
    # con la API key). Con el punto tomado, todas las decisiones usan sentencias posteriores y
    # ningun objeto cargado antes.
    acquire_queue_point(db)

    # 1) Bloquear la propia fila del Shipment antes de leer/decidir nada. Se conserva SIEMPRE:
    # cancelar, cambiar el estado y actualizar el riesgo NO toman el punto de serializacion y
    # compiten por esta fila. populate_existing(): el estado leido es el mas reciente aunque la
    # Session ya conociera el objeto.
    shipment = (
        db.query(Shipment)
        .filter(Shipment.id == shipment_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if shipment is None:
        db.rollback()  # libera el punto de inmediato, sin esperar al cierre de la sesion
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Envio no encontrado")

    # 2) Idempotencia (D3), ya con el shipment bloqueado y con su estado mas reciente: si ya no
    # esta pending (assigned, in_transit, delivered o cancelled) se devuelve tal cual, sin buscar
    # recursos, sin commit y sin publicar el evento de nuevo. Nunca recibe 409.
    if shipment.status != OrderStatus.pending:
        response = {
            "id": shipment.id,
            "order_id": shipment.order_id,
            "vehicle_id": shipment.vehicle_id,
            "driver_id": shipment.driver_id,
            "status": shipment.status,
            "message": "El envio ya estaba asignado",
            "assignment_created": False,
        }
        db.rollback()  # los valores ya se copiaron: el rollback expira los atributos del ORM
        return response

    # 3) Inconsistencia de datos: pending con datos de asignacion (basta uno de los cuatro, que la
    # asignacion fija a la vez). No es idempotencia: 500 sin modificar nada ni publicar eventos. El
    # Shipment sigue pending, permanece en la cola y los posteriores reciben 409 (FIFO no se relaja).
    anomalous = [
        name
        for name in ("vehicle_id", "driver_id", "assigned_at", "estimated_delivery")
        if getattr(shipment, name) is not None
    ]
    if anomalous:
        logger.error(
            "Inconsistencia FIFO: el shipment %s esta pending con campos de asignacion no nulos: %s",
            shipment_id,
            ", ".join(anomalous),
        )
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=FIFO_INTERNAL_ERROR_DETAIL)

    # 4) Posicion en la cola: el primer Shipment pending (orders.created_at ASC, shipments.id ASC),
    # leido con una consulta propia posterior a la adquisicion del punto. Consulta simple: sin
    # FOR UPDATE ni SKIP LOCKED (saltaria a un anterior bloqueado y dejaria pasar a uno posterior).
    # La cola incluye a TODOS los pending, tambien a los que tienen una inconsistencia.
    first_pending_id = db.execute(
        select(Shipment.id)
        .join(Order, Order.id == Shipment.order_id)
        .where(Shipment.status == OrderStatus.pending)
        .order_by(Order.created_at.asc(), Shipment.id.asc())
        .limit(1)
    ).scalar_one_or_none()
    if first_pending_id != shipment.id:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El envio no es el siguiente de la cola de pendientes",
        )

    # 5-6) Seleccion FIFO del vehiculo disponible. Con el punto de serializacion, dos asignaciones
    # nunca compiten entre si por recursos; SKIP LOCKED se conserva porque evita que el punto
    # global quede detenido por filas de Vehicle/Driver retenidas por operaciones que NO toman el
    # punto (cancelar, cambiar el estado de un vehiculo o conductor): esta salta esa fila y toma la
    # siguiente en vez de esperar.
    vehicle_query = (
        db.query(Vehicle)
        .filter(Vehicle.status == VehicleStatus.available)
        .order_by(Vehicle.created_at)
    )
    if db.bind.dialect.name == "postgresql":
        vehicle_query = vehicle_query.with_for_update(skip_locked=True)
    vehicle = vehicle_query.first()
    if vehicle is None:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No hay vehiculos disponibles")

    # Mismo patron para el conductor disponible.
    driver_query = (
        db.query(Driver)
        .filter(Driver.status == DriverStatus.available)
        .order_by(Driver.created_at)
    )
    if db.bind.dialect.name == "postgresql":
        driver_query = driver_query.with_for_update(skip_locked=True)
    driver = driver_query.first()
    if driver is None:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No hay conductores disponibles")

    # 7) Asignacion real: recursos, estado del shipment, ETA y espejo en Order, todo dentro de la
    # misma transaccion (un unico commit).
    now = datetime.now(timezone.utc)
    shipment.vehicle_id = vehicle.id
    shipment.driver_id = driver.id
    shipment.status = OrderStatus.assigned
    shipment.assigned_at = now
    shipment.estimated_delivery = now + timedelta(hours=4)
    vehicle.status = VehicleStatus.in_use
    driver.status = DriverStatus.busy

    order = shipment.order
    order.status = OrderStatus.assigned

    # 8) Un unico commit para toda la asignacion (libera tambien el punto de serializacion).
    db.commit()
    db.refresh(shipment)

    # 9) Publicar el evento solo despues de un commit exitoso, y solo en este camino real de
    # asignacion (nunca en el idempotente, ni en 400, 409 o 500).
    publish_shipment_status_changed(shipment.id, shipment.status)

    return {
        "id": shipment.id,
        "order_id": shipment.order_id,
        "vehicle_id": shipment.vehicle_id,
        "driver_id": shipment.driver_id,
        "status": shipment.status,
        "message": f"Asignado vehiculo {vehicle.plate} (conductor: {driver.name})",
        "assignment_created": True,
    }
