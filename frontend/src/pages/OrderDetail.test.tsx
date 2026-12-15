/**
 * OrderDetail (código real, con los servicios HTTP simulados) frente al contrato temporal del
 * master spec (secciones 6 y 14): las fechas del envío se interpretan como UTC y se presentan en
 * America/Bogota con la etiqueta «Hora Colombia». Las expectativas son textos literales.
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { OrderDetail } from '@/pages/OrderDetail'
import { getOrder } from '@/services/orders'
import { getShipment, listShipments } from '@/services/shipments'
import type { Order } from '@/types/orders'
import type { Shipment } from '@/types/shipments'
import { recordDom } from '@/test/domFingerprint'

vi.mock('@/services/orders', () => ({ getOrder: vi.fn(), cancelOrder: vi.fn() }))
vi.mock('@/services/shipments', () => ({ getShipment: vi.fn(), listShipments: vi.fn() }))
vi.mock('@/services/drivers', () => ({ listDrivers: vi.fn() }))
vi.mock('@/services/vehicles', () => ({ listVehicles: vi.fn() }))

const ORDER: Order = {
  id: '22222222-2222-4222-8222-222222222222',
  customer_name: 'Cliente Prueba',
  origin_address: 'Origen',
  destination_address: 'Destino',
  priority: 'normal',
  status: 'in_transit',
  created_at: '2026-01-15T14:00:00',
}

function shipment(estimated: string | null, actual: string | null): Shipment {
  return {
    id: '33333333-3333-4333-8333-333333333333',
    order_id: ORDER.id,
    vehicle_id: null, // sin asignar: no hace falta simular listDrivers / listVehicles
    driver_id: null,
    estimated_delivery: estimated,
    actual_delivery: actual,
    status: 'in_transit',
    delay_risk_score: null,
  }
}

async function renderDetail(estimated: string | null, actual: string | null) {
  const detail = shipment(estimated, actual)
  vi.mocked(getOrder).mockResolvedValue(ORDER)
  vi.mocked(listShipments).mockResolvedValue([detail])
  vi.mocked(getShipment).mockResolvedValue(detail)
  const view = render(
    <MemoryRouter initialEntries={[`/orders/${ORDER.id}`]}>
      <Routes>
        <Route path="/orders/:id" element={<OrderDetail />} />
      </Routes>
    </MemoryRouter>,
  )
  await screen.findByText(/Entrega estimada:/)
  return view
}

function deliveryTexts(container: HTMLElement): { estimated: string; actual: string } {
  const paragraphs = Array.from(container.querySelectorAll('p')).map((p) => p.textContent ?? '')
  return {
    estimated: paragraphs.find((t) => t.startsWith('Entrega estimada:')) ?? '',
    actual: paragraphs.find((t) => t.startsWith('Entrega real:')) ?? '',
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

// estimated = 19:00Z (14:00 Bogotá); actual = 18:42:30.123456Z (13:42 Bogotá)
const SAME_INSTANTS = [
  ['sin designador', '2026-01-15T19:00:00', '2026-01-15T18:42:30.123456'],
  ['con Z', '2026-01-15T19:00:00Z', '2026-01-15T18:42:30.123456Z'],
  ['con +00:00', '2026-01-15T19:00:00+00:00', '2026-01-15T18:42:30.123456+00:00'],
  ['con -05:00 y la hora equivalente', '2026-01-15T14:00:00-05:00', '2026-01-15T13:42:30.123456-05:00'],
] as const

describe('OrderDetail: fechas del envío', () => {
  it.each(SAME_INSTANTS)('%s: se presentan en Hora Colombia', async (_label, estimated, actual) => {
    const { container } = await renderDetail(estimated, actual)
    expect(deliveryTexts(container)).toEqual({
      estimated: 'Entrega estimada: 15/01/2026 14:00 (Hora Colombia)',
      actual: 'Entrega real: 15/01/2026 13:42 (Hora Colombia)',
    })
  })

  it('las cuatro formas del mismo instante producen exactamente el mismo DOM', async () => {
    const html: string[] = []
    for (const [, estimated, actual] of SAME_INSTANTS) {
      const { container, unmount } = await renderDetail(estimated, actual)
      html.push(container.innerHTML)
      unmount()
    }
    expect(new Set(html).size).toBe(1)
  })

  it('en julio Bogotá sigue en UTC-5 (sin horario de verano)', async () => {
    const { container } = await renderDetail('2026-07-15T19:00:00', null)
    expect(deliveryTexts(container).estimated).toBe('Entrega estimada: 15/07/2026 14:00 (Hora Colombia)')
  })

  it('una fecha nula se muestra como «—» y una inválida como «Fecha inválida»', async () => {
    const nulls = await renderDetail('2026-01-15T19:00:00', null)
    expect(deliveryTexts(nulls.container).actual).toBe('Entrega real: —')
    nulls.unmount()
    const invalid = await renderDetail('no es una fecha', null)
    expect(deliveryTexts(invalid.container).estimated).toBe('Entrega estimada: Fecha inválida')
  })

  it('registra el DOM canónico para compararlo entre zonas de ejecución', async () => {
    const { container } = await renderDetail('2026-01-15T19:00:00', '2026-01-15T18:42:30.123456')
    recordDom('OrderDetail', container.innerHTML)
    expect(deliveryTexts(container).estimated).toBe('Entrega estimada: 15/01/2026 14:00 (Hora Colombia)')
  })
})
