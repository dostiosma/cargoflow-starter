import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.deps import get_current_user, require_admin_identity
from app.models import Driver, OrderStatus, Shipment, User, UserRole
from app.operating_day import operating_day_bounds_utc
from app.schemas import DriverOut, DriverRouteShipmentOut

router = APIRouter(prefix="/api/drivers", tags=["drivers"])

# Un unico 403 para la ruta del conductor (spec seccion 7): el mismo codigo, texto y cabeceras para un driver
# que pide un id ajeno o inexistente, un driver sin Driver asociado y un rol que no es admin ni driver, exista
# o no el Driver pedido. Quien lo recibe no puede distinguir entre ellos.
DRIVER_ROUTE_FORBIDDEN_DETAIL = "No tiene permiso para consultar la ruta de este conductor"


def _driver_route_forbidden() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=DRIVER_ROUTE_FORBIDDEN_DETAIL)


@router.get("", response_model=list[DriverOut])
def list_drivers(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_identity),
):
    return db.query(Driver).order_by(Driver.name).all()


@router.get("/{driver_id}/shipments", response_model=list[DriverRouteShipmentOut])
def driver_route(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Spec seccion 7, "ruta del conductor". `driver_id` es el Driver.id, no el User.id.
    #
    # Autorizacion por rol (lista de permitidos), ANTES de consultar la existencia del Driver:
    # - admin: puede consultar cualquier Driver; un id inexistente es 404 (mas abajo).
    # - driver: la propiedad se comprueba ANTES de consultar si el Driver existe, para que un
    #   `driver` que pida un id ajeno reciba 403 exista o no ese Driver (el 404 solo lo ve un
    #   `admin`). Un `driver` sin Driver asociado no puede consultar ninguna ruta: su id propio
    #   es None, que nunca coincide.
    # - cualquier otro rol: 403 inmediato, sin consultar drivers ni shipments y con el mismo
    #   resultado exista o no el Driver: no hereda los permisos de admin.
    if current_user.role == UserRole.admin:
        pass
    elif current_user.role == UserRole.driver:
        own_driver_id = db.query(Driver.id).filter(Driver.user_id == current_user.id).scalar()
        if own_driver_id != driver_id:
            raise _driver_route_forbidden()
    else:
        raise _driver_route_forbidden()

    if db.query(Driver.id).filter(Driver.id == driver_id).first() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conductor no encontrado")

    # Ruta = activos (assigned / in_transit, de cualquier dia) + terminales
    # (delivered / cancelled) cuya actual_delivery cae en el dia operativo en curso:
    # inicio inclusive, fin exclusive. No se filtra por estado dentro de cada grupo.
    day_start, day_end = operating_day_bounds_utc()

    return (
        db.query(Shipment)
        .options(joinedload(Shipment.order))
        .filter(Shipment.driver_id == driver_id)
        .filter(
            or_(
                Shipment.status.in_([OrderStatus.assigned, OrderStatus.in_transit]),
                and_(
                    Shipment.status.in_([OrderStatus.delivered, OrderStatus.cancelled]),
                    Shipment.actual_delivery >= day_start,
                    Shipment.actual_delivery < day_end,
                ),
            )
        )
        .order_by(Shipment.assigned_at.asc(), Shipment.id.asc())
        .all()
    )
