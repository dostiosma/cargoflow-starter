/**
 * Detalle de un pedido. Bloque 3A.4: vista sobre GET /api/orders/{id},
 * GET /api/shipments y GET /api/shipments/{id}. La escritura se limita
 * a la cancelación administrativa (PATCH /api/orders/{id}/status con
 * exclusivamente `{ status: 'cancelled' }`, secciones 6 y 7 del master
 * spec); el progreso operacional (assigned → in_transit → delivered)
 * lo controla el Shipment, no esta pantalla.
 *
 * El backend no expone un filtro por order_id (routers/shipments.py
 * solo tiene list y detail, sin query params), así que la relación
 * se resuelve en el cliente en dos pasos, usando los IDs reales del
 * contrato:
 *   1. listShipments() para encontrar el shipment cuyo order_id
 *      coincide con el id del pedido.
 *   2. getShipment(id) sobre ese shipment para traer el registro
 *      que efectivamente se muestra.
 *
 * Coherencia de datos: el backend crea Order y Shipment en la misma
 * transacción (D1/D2, sección 6), así que un pedido sin shipment NO
 * es un estado normal: se muestra como advertencia de inconsistencia
 * (solo cuando listShipments() cargó bien y no trae un shipment del
 * pedido) y no se ofrece cancelar.
 *
 * Errores de carga, separados por consulta: solo un 404 de
 * getOrder() significa "pedido no encontrado"; cualquier otro fallo de
 * getOrder() es un error de carga del pedido. Un fallo (incluso 404)
 * de listShipments() o getShipment() es un error de la consulta del
 * envío: nunca vuelve inexistente al pedido ni se confunde con la
 * inconsistencia.
 *
 * Navegación entre pedidos: la ruta orders/:id reutiliza el mismo
 * elemento al cambiar el id, así que OrderDetail monta OrderDetailView
 * con key={id}. Cada id es una instancia nueva con todo el estado
 * inicial (cargando, sin datos, sin errores, sin confirmación de
 * cancelación abierta): nunca hay un render con datos del pedido
 * anterior bajo el id nuevo. Las respuestas asíncronas de una
 * solicitud que ya no corresponde al pedido visible se descartan:
 * bandera `active` en el efecto de carga e id visible (`viewedId`)
 * comparado con el de la solicitud en la cancelación.
 *
 * Asignación: driver_id y vehicle_id son UUID, así que se resuelven a
 * nombre de conductor y placa con listDrivers() y listVehicles() (no
 * hay GET /api/drivers/{id} ni GET /api/vehicles/{id}). Un fallo al
 * resolverlos no rompe el detalle: se muestra un texto de error en
 * ese campo.
 *
 * Cancelación: la UI solo la ofrece con order.status en pending,
 * assigned o in_transit y con el shipment cargado. El backend la
 * decide según el estado del Shipment y responde solo con el Order,
 * así que tras cancelar se vuelve a pedir el shipment para mostrar su
 * estado, actual_delivery y delay_risk_score actualizados sin
 * recargar la página. vehicle_id y driver_id se conservan al cancelar
 * (el backend solo libera el estado de Vehicle y Driver), por eso los
 * textos de la asignación siguen visibles.
 */

import { useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import axios from 'axios'
import { Button } from '@/components/ui/button'
import { formatApiDateTime } from '@/lib/utcDate'
import { listDrivers } from '@/services/drivers'
import { cancelOrder, getOrder } from '@/services/orders'
import { getShipment, listShipments } from '@/services/shipments'
import { listVehicles } from '@/services/vehicles'
import type { Order, OrderStatus } from '@/types/orders'
import type { Shipment } from '@/types/shipments'

/** Estados del pedido desde los que se ofrece cancelar (sección 6 del master spec). */
const CANCELLABLE_STATUSES: readonly OrderStatus[] = ['pending', 'assigned', 'in_transit']

const UNASSIGNED = 'Sin asignar'

/** Shipment ya cargado junto con los textos legibles de su asignación. */
interface ShipmentInfo {
  shipment: Shipment
  driverLabel: string
  vehicleLabel: string
}

/**
 * Resuelve un id contra una lista del backend y devuelve el texto a
 * mostrar. Nunca rechaza: un fallo de la lista se convierte en un
 * texto de error para ese campo y no afecta al resto del detalle.
 */
async function lookupLabel<T extends { id: string }>(
  id: string | null,
  load: () => Promise<T[]>,
  getLabel: (item: T) => string,
  texts: { failed: string; missing: string },
): Promise<string> {
  if (id === null) return UNASSIGNED
  try {
    const item = (await load()).find((candidate) => candidate.id === id)
    return item ? getLabel(item) : `${texts.missing} (${id})`
  } catch (err) {
    console.error(err)
    return texts.failed
  }
}

async function buildShipmentInfo(shipment: Shipment): Promise<ShipmentInfo> {
  const [driverLabel, vehicleLabel] = await Promise.all([
    lookupLabel(shipment.driver_id, listDrivers, (driver) => driver.name, {
      failed: 'No se pudo cargar el nombre del conductor',
      missing: 'Conductor no encontrado',
    }),
    lookupLabel(shipment.vehicle_id, listVehicles, (vehicle) => vehicle.plate, {
      failed: 'No se pudo cargar la placa del vehículo',
      missing: 'Vehículo no encontrado',
    }),
  ])
  return { shipment, driverLabel, vehicleLabel }
}

/** Resultado de buscar el shipment del pedido (cada caso tiene un texto distinto en la UI). */
type ShipmentLoad =
  | { status: 'found'; info: ShipmentInfo }
  /** listShipments() cargó bien y no trae un shipment del pedido: inconsistencia de datos. */
  | { status: 'missing' }
  /** Falló listShipments() o getShipment(): error de la consulta, no del pedido. */
  | { status: 'error' }

type LoadResult =
  | { kind: 'order_not_found' }
  | { kind: 'order_error' }
  | { kind: 'loaded'; order: Order; shipment: ShipmentLoad }

function isNotFound(err: unknown): boolean {
  return axios.isAxiosError(err) && err.response?.status === 404
}

/**
 * Carga pedido y shipment clasificando cada fallo según la consulta
 * que lo produjo. Nunca rechaza: todo error queda representado en el
 * resultado, así ninguno se convierte en "pedido no encontrado".
 */
async function loadOrderDetail(orderId: string): Promise<LoadResult> {
  const [orderResult, shipmentsResult] = await Promise.allSettled([
    getOrder(orderId),
    listShipments(),
  ])

  if (orderResult.status === 'rejected') {
    console.error(orderResult.reason)
    // Un 404 real de GET /api/orders/{id} sí significa "no
    // encontrado" (backend/app/routers/orders.py lanza
    // HTTPException 404 cuando el id no existe). Cualquier otro
    // fallo (red, 401, 500) es un error de carga, no un pedido
    // inexistente — no deben verse igual en la UI.
    return isNotFound(orderResult.reason) ? { kind: 'order_not_found' } : { kind: 'order_error' }
  }
  const order = orderResult.value

  if (shipmentsResult.status === 'rejected') {
    console.error(shipmentsResult.reason)
    return { kind: 'loaded', order, shipment: { status: 'error' } }
  }

  const match = shipmentsResult.value.find((s) => s.order_id === order.id)
  if (!match) return { kind: 'loaded', order, shipment: { status: 'missing' } }

  let detail: Shipment
  try {
    detail = await getShipment(match.id)
  } catch (err) {
    console.error(err)
    return { kind: 'loaded', order, shipment: { status: 'error' } }
  }
  return {
    kind: 'loaded',
    order,
    shipment: { status: 'found', info: await buildShipmentInfo(detail) },
  }
}

function cancelErrorMessage(err: unknown): string {
  if (axios.isAxiosError(err)) {
    switch (err.response?.status) {
      case 404:
        return 'Pedido no encontrado.'
      case 400:
        return 'El pedido no se puede cancelar en su estado actual. Recarga la página para ver el estado más reciente.'
      case 409:
        return 'No se pudo cancelar: el pedido no tiene un envío asociado (inconsistencia de datos). No se modificó nada.'
      case 500:
        return 'El servidor detectó un error interno. Verifica el estado del pedido antes de volver a intentarlo. Si el problema persiste, contacta al administrador.'
    }
  }
  return 'No se pudo cancelar el pedido. Inténtalo de nuevo.'
}

export function OrderDetail() {
  const { id } = useParams()
  // key={id}: al cambiar de pedido se descarta la instancia anterior y su
  // estado completo (ver cabecera). No quitar la key sin reiniciar a mano
  // todo el estado de OrderDetailView: el lint del proyecto prohíbe hacerlo
  // dentro de un efecto y, además, dejaría un render con datos obsoletos.
  return <OrderDetailView key={id} id={id} />
}

function OrderDetailView({ id }: { id: string | undefined }) {
  const [order, setOrder] = useState<Order | null>(null)
  const [shipmentInfo, setShipmentInfo] = useState<ShipmentInfo | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [shipmentLoadError, setShipmentLoadError] = useState(false)
  const [confirmingCancel, setConfirmingCancel] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [cancelError, setCancelError] = useState<string | null>(null)
  const [shipmentSyncError, setShipmentSyncError] = useState(false)

  // Id del pedido que esta vista muestra ahora (undefined si se desmontó). La
  // cancelación lo compara con el id de su solicitud tras cada await: si el
  // usuario ya navegó a otro pedido, el resultado se descarta. Se vuelve a
  // asignar en el efecto porque StrictMode ejecuta montar → limpiar → montar.
  const viewedId = useRef(id)
  useEffect(() => {
    viewedId.current = id
    return () => {
      viewedId.current = undefined
    }
  }, [id])

  useEffect(() => {
    if (!id) return
    // `active` es propio de ESTA ejecución del efecto: la limpieza lo apaga
    // al cambiar el id o al desmontar, y toda respuesta que llegue después
    // (resultado, error o finally) se ignora.
    let active = true
    loadOrderDetail(id)
      .then((result) => {
        if (!active) return
        if (result.kind === 'order_error') {
          setError(true)
        } else if (result.kind === 'order_not_found') {
          setOrder(null)
        } else {
          setOrder(result.order)
          setShipmentInfo(result.shipment.status === 'found' ? result.shipment.info : null)
          setShipmentLoadError(result.shipment.status === 'error')
        }
      })
      .catch((err) => {
        if (!active) return
        // loadOrderDetail no rechaza; si algo inesperado lanza, se
        // muestra como error de carga y no como pedido inexistente.
        console.error(err)
        setError(true)
      })
      .finally(() => {
        // Una solicitud anterior no puede apagar la carga de la actual.
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [id])

  const handleConfirmCancel = async () => {
    if (!id || cancelling) return
    setCancelError(null)
    setShipmentSyncError(false)
    setCancelling(true)
    try {
      const updated = await cancelOrder(id)
      // Si el usuario navegó a otro pedido mientras el PATCH estaba en
      // vuelo, la petición ya salió y el backend la procesa, pero su
      // resultado no se aplica a la vista del otro pedido.
      if (viewedId.current !== id) return
      setOrder(updated)
      // La respuesta del PATCH es solo el Order: el Shipment cambió
      // en el backend (status, actual_delivery, delay_risk_score), así
      // que se vuelve a pedir. vehicle_id y driver_id no cambian al
      // cancelar, por eso los textos de la asignación se conservan.
      if (shipmentInfo) {
        try {
          const refreshed = await getShipment(shipmentInfo.shipment.id)
          if (viewedId.current !== id) return
          setShipmentInfo({ ...shipmentInfo, shipment: refreshed })
        } catch (err) {
          console.error(err)
          if (viewedId.current === id) setShipmentSyncError(true)
        }
      }
    } catch (err) {
      console.error(err)
      if (viewedId.current === id) setCancelError(cancelErrorMessage(err))
    } finally {
      if (viewedId.current === id) {
        setCancelling(false)
        setConfirmingCancel(false)
      }
    }
  }

  if (loading) return <p className="text-sm text-muted-foreground">Cargando...</p>
  if (error) {
    return (
      <p role="alert" className="text-sm text-destructive">
        No se pudo cargar el pedido.
      </p>
    )
  }
  if (!order) return <p className="text-sm text-muted-foreground">Pedido no encontrado.</p>

  // Sin shipment cargado (inconsistencia o error de consulta) no se ofrece cancelar.
  const canCancel = CANCELLABLE_STATUSES.includes(order.status) && shipmentInfo !== null

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <h1 className="text-lg font-medium">{order.customer_name}</h1>
        <p className="text-sm">Origen: {order.origin_address}</p>
        <p className="text-sm">Destino: {order.destination_address}</p>
        <p className="text-sm">Prioridad: {order.priority}</p>
        <p className="text-sm">Estado: {order.status}</p>

        {canCancel &&
          (confirmingCancel ? (
            <div role="group" aria-label="Confirmar cancelación" className="flex flex-col gap-2 rounded border p-3">
              <p className="text-sm">
                ¿Cancelar este pedido? Se cancelará también su envío y se liberarán los recursos
                asignados. Esta acción no se puede deshacer.
              </p>
              <div className="flex items-center gap-2">
                <Button variant="destructive" onClick={handleConfirmCancel} disabled={cancelling}>
                  {cancelling ? 'Cancelando...' : 'Sí, cancelar pedido'}
                </Button>
                <Button
                  variant="outline"
                  onClick={() => setConfirmingCancel(false)}
                  disabled={cancelling}
                >
                  Volver
                </Button>
              </div>
            </div>
          ) : (
            <Button
              variant="destructive"
              className="self-start"
              onClick={() => {
                setCancelError(null)
                setConfirmingCancel(true)
              }}
            >
              Cancelar pedido
            </Button>
          ))}

        {cancelError && (
          <p role="alert" className="text-sm text-destructive">
            {cancelError}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-2 border-t pt-4">
        <h2 className="text-sm font-medium">Envío</h2>
        {shipmentInfo ? (
          <>
            {shipmentSyncError && (
              <p role="alert" className="text-sm text-destructive">
                El pedido se canceló, pero no se pudo actualizar la información del envío. Recarga
                la página para verla.
              </p>
            )}
            <p className="text-sm">Estado del envío: {shipmentInfo.shipment.status}</p>
            <p className="text-sm">Vehículo: {shipmentInfo.vehicleLabel}</p>
            <p className="text-sm">Conductor: {shipmentInfo.driverLabel}</p>
            <p className="text-sm">
              Entrega estimada: {formatApiDateTime(shipmentInfo.shipment.estimated_delivery) ?? '—'}
            </p>
            <p className="text-sm">
              Entrega real: {formatApiDateTime(shipmentInfo.shipment.actual_delivery) ?? '—'}
            </p>
            <p className="text-sm">
              Riesgo de retraso: {shipmentInfo.shipment.delay_risk_score ?? '—'}
            </p>
          </>
        ) : shipmentLoadError ? (
          <p role="alert" className="text-sm text-destructive">
            No se pudo cargar el envío de este pedido. Recarga la página para intentarlo de nuevo.
          </p>
        ) : (
          <div
            role="alert"
            className="flex flex-col gap-1 rounded border border-destructive/50 p-3 text-sm text-destructive"
          >
            <p className="font-medium">Inconsistencia de datos</p>
            <p>
              No se encontró el envío de este pedido. El sistema crea el pedido y su envío en la
              misma transacción, así que esto indica una inconsistencia que debe revisarse en el
              backend. Mientras falte el envío no se ofrece cancelar el pedido.
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
