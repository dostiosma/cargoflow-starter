/**
 * OrdersTable (código real) frente al contrato temporal del master spec (secciones 6 y 14).
 * Las expectativas son textos literales, no importadas del helper: así la prueba falla si el
 * componente deja de pasar por la interpretación UTC / presentación en America/Bogota.
 */
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { OrdersTable } from '@/components/OrdersTable'
import type { Order } from '@/types/orders'
import { recordDom } from '@/test/domFingerprint'

const BASE_ORDER: Order = {
  id: '11111111-1111-4111-8111-111111111111',
  customer_name: 'Cliente Prueba',
  origin_address: 'Origen',
  destination_address: 'Destino',
  priority: 'normal',
  status: 'pending',
  created_at: '2026-01-15T15:00:00',
}

function renderTable(createdAt: string) {
  return render(
    <MemoryRouter>
      <OrdersTable orders={[{ ...BASE_ORDER, created_at: createdAt }]} />
    </MemoryRouter>,
  )
}

function createdCell(container: HTMLElement): string | null | undefined {
  return container.querySelector('tbody tr td:last-child')?.textContent
}

// 2026-01-16T02:00:00Z son las 21:00 del 15 de enero en Bogotá: el día cambia respecto al texto.
const SAME_INSTANT = [
  ['sin designador', '2026-01-16T02:00:00'],
  ['con Z', '2026-01-16T02:00:00Z'],
  ['con +00:00', '2026-01-16T02:00:00+00:00'],
  ['con -05:00 y la hora equivalente', '2026-01-15T21:00:00-05:00'],
] as const

describe('OrdersTable: columna «Creado»', () => {
  it.each(SAME_INSTANT)('%s se presenta con el día de Bogotá (15/01/2026), no con el día UTC (16)', (_label, text) => {
    const { container } = renderTable(text)
    expect(createdCell(container)).toBe('15/01/2026')
  })

  it('las cuatro formas del mismo instante producen exactamente el mismo DOM', () => {
    const html = SAME_INSTANT.map(([, text]) => renderTable(text).container.innerHTML)
    expect(new Set(html).size).toBe(1)
  })

  it('un instante de la tarde del mismo día UTC conserva el día de Bogotá', () => {
    expect(createdCell(renderTable('2026-01-15T15:00:00').container)).toBe('15/01/2026')
    expect(createdCell(renderTable('2026-07-15T15:00:00').container)).toBe('15/07/2026')
  })

  it('la cabecera de la columna lleva la etiqueta visible «Hora Colombia»', () => {
    const { container } = renderTable('2026-01-15T15:00:00')
    const headers = Array.from(container.querySelectorAll('thead th')).map((th) => th.textContent)
    expect(headers.at(-1)).toBe('Creado (Hora Colombia)')
  })

  it('un valor inválido se muestra como «Fecha inválida», no como una fecha inventada', () => {
    expect(createdCell(renderTable('no es una fecha').container)).toBe('Fecha inválida')
  })

  it('registra el DOM canónico para compararlo entre zonas de ejecución', () => {
    const { container } = renderTable('2026-01-16T02:00:00')
    recordDom('OrdersTable', container.innerHTML)
    expect(createdCell(container)).toBe('15/01/2026')
  })
})
