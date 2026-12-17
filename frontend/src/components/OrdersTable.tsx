/**
 * Tabla de pedidos, reutilizable. Bloque 3A.3: solo presenta los
 * campos reales de `Order` (backend/app/schemas.py::OrderOut) — sin
 * inventar columnas, sin acciones. `id` se usa como key y como
 * destino del link a /orders/:id, no se muestra como columna.
 *
 * `created_at` llega como texto UTC con sufijo `Z` (master spec, sección 6, «Serialización de las
 * respuestas HTTP»); un texto sin designador de zona (dato heredado o fuente externa) también se
 * interpreta como UTC. Se presenta en America/Bogota vía @/lib/utcDate (master spec, sección 6).
 * Nunca se parsea con `new Date(texto)`: eso lo leería en la zona local del navegador.
 */

import { Link } from 'react-router-dom'
import { PRESENTATION_ZONE_LABEL, formatApiDate } from '@/lib/utcDate'
import type { Order } from '@/types/orders'

export function OrdersTable({ orders }: { orders: Order[] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          <th className="py-2 pr-4 font-normal">Cliente</th>
          <th className="py-2 pr-4 font-normal">Origen</th>
          <th className="py-2 pr-4 font-normal">Destino</th>
          <th className="py-2 pr-4 font-normal">Prioridad</th>
          <th className="py-2 pr-4 font-normal">Estado</th>
          <th className="py-2 font-normal">Creado ({PRESENTATION_ZONE_LABEL})</th>
        </tr>
      </thead>
      <tbody>
        {orders.map((order) => (
          <tr key={order.id} className="border-b last:border-0">
            <td className="py-2 pr-4">
              <Link to={`/orders/${order.id}`} className="underline">
                {order.customer_name}
              </Link>
            </td>
            <td className="py-2 pr-4">{order.origin_address}</td>
            <td className="py-2 pr-4">{order.destination_address}</td>
            <td className="py-2 pr-4">{order.priority}</td>
            <td className="py-2 pr-4">{order.status}</td>
            <td className="py-2">{formatApiDate(order.created_at) ?? '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
