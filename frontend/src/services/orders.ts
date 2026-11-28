/**
 * Servicio de lectura y escritura de pedidos (orders).
 *
 * Block 3A.1 cubría GET: listar y detalle. Block 3B.1 agregó
 * createOrder. Block 3B.2 agregó la escritura de estado; desde el
 * rediseño de cancelación es cancelOrder, que llama a PATCH
 * /api/orders/{id}/status enviando exclusivamente
 * `{ status: 'cancelled' }` (el endpoint no acepta otro valor).
 */

import { apiClient } from '@/services/api'
import type { Order, OrderCreate, OrderStatusUpdate } from '@/types/orders'

const ORDERS_PATH = '/api/orders'

export async function listOrders(): Promise<Order[]> {
  const { data } = await apiClient.get<Order[]>(ORDERS_PATH)
  return data
}

export async function getOrder(id: string): Promise<Order> {
  const { data } = await apiClient.get<Order>(`${ORDERS_PATH}/${id}`)
  return data
}

export async function createOrder(payload: OrderCreate): Promise<Order> {
  const { data } = await apiClient.post<Order>(ORDERS_PATH, payload)
  return data
}

export async function cancelOrder(id: string): Promise<Order> {
  const payload: OrderStatusUpdate = { status: 'cancelled' }
  const { data } = await apiClient.patch<Order>(`${ORDERS_PATH}/${id}/status`, payload)
  return data
}
