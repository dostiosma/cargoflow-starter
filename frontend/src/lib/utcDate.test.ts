/**
 * Contrato temporal de React (master spec, secciones 6 y 14).
 *
 * Todas las expectativas son instantes absolutos (Date.UTC) o textos fijos: no dependen de la zona
 * de ejecución. Se ejecutan con TZ=America/Bogota por defecto y, con `npm run test:tz`, en UTC,
 * America/Bogota, America/New_York (enero y julio) y Asia/Tokyo.
 */
import { describe, expect, it } from 'vitest'
import {
  INVALID_DATE_TEXT,
  PRESENTATION_TIME_ZONE,
  PRESENTATION_ZONE_LABEL,
  formatApiDate,
  formatApiDateTime,
  parseApiInstant,
} from '@/lib/utcDate'

const T_2026_01_15_1500Z = Date.UTC(2026, 0, 15, 15, 0, 0)

// getTimezoneOffset() esperado (minutos al oeste de UTC) de cada zona de la matriz.
const EXPECTED_OFFSETS: Record<string, { jan: number; jul: number }> = {
  UTC: { jan: 0, jul: 0 },
  'America/Bogota': { jan: 300, jul: 300 },
  'America/New_York': { jan: 300, jul: 240 },
  'Asia/Tokyo': { jan: -540, jul: -540 },
}

describe('entorno de ejecución', () => {
  it('la zona pedida en TZ es la efectiva (si no, las demás pruebas pasarían en vacío)', () => {
    const requested = process.env.TZ
    expect(requested, 'globalSetup debe haber fijado TZ').toBeTruthy()
    expect(Intl.DateTimeFormat().resolvedOptions().timeZone).toBe(requested)
    const expected = EXPECTED_OFFSETS[requested ?? '']
    if (expected) {
      expect(new Date(2026, 0, 15).getTimezoneOffset()).toBe(expected.jan)
      expect(new Date(2026, 6, 15).getTimezoneOffset()).toBe(expected.jul)
    }
  })
})

describe('parseApiInstant: un texto sin designador es UTC', () => {
  it.each([
    ['sin designador', '2026-01-15T15:00:00'],
    ['con Z', '2026-01-15T15:00:00Z'],
    ['con +00:00', '2026-01-15T15:00:00+00:00'],
    ['con +0000', '2026-01-15T15:00:00+0000'],
    ['con offset -05:00 y la hora equivalente (10:00)', '2026-01-15T10:00:00-05:00'],
    ['con offset +09:00 y la hora equivalente (00:00 del día siguiente)', '2026-01-16T00:00:00+09:00'],
  ])('%s da el mismo instante que 2026-01-15T15:00:00Z', (_label, text) => {
    expect(parseApiInstant(text)?.getTime()).toBe(T_2026_01_15_1500Z)
  })

  it('un offset -05:00 con la MISMA hora no es equivalente: 15:00-05:00 son las 20:00Z', () => {
    expect(parseApiInstant('2026-01-15T15:00:00-05:00')?.getTime()).toBe(Date.UTC(2026, 0, 15, 20, 0, 0))
  })

  // Enero y julio cubren los dos offsets estacionales de Nueva York en la matriz de pruebas.
  // Las cadenas 02:30 (marzo) y 01:30 (noviembre) son instantes UTC válidos. Aunque coincidan
  // con horas inexistente o ambigua al interpretarlas como hora local de Nueva York, aquí deben
  // interpretarse siempre como UTC. También se cubren límites de día/año y un 29 de febrero.
  it.each([
    '2026-01-15T15:00:00',
    '2026-07-15T15:00:00',
    '2026-03-08T02:30:00',
    '2026-11-01T01:30:00',
    '2026-01-01T00:00:00',
    '2026-12-31T23:59:59',
    '2028-02-29T12:00:00',
  ])('%s: sin designador, con Z y con +00:00 dan el mismo instante, en cualquier zona de ejecución', (text) => {
    const oracle = Date.parse(`${text}Z`) // Z explícito: no depende de la zona local
    expect(parseApiInstant(text)?.getTime()).toBe(oracle)
    expect(parseApiInstant(`${text}Z`)?.getTime()).toBe(oracle)
    expect(parseApiInstant(`${text}+00:00`)?.getTime()).toBe(oracle)
  })

  it.each([
    ['2026-03-08T01:00:00', '2026-03-08T05:00:00'], // día de inicio de horario de verano en EE. UU.
    ['2026-11-01T00:00:00', '2026-11-01T04:00:00'], // día de fin de horario de verano en EE. UU.
    ['2026-01-15T15:00:00', '2026-01-15T19:00:00'],
  ])('estimated_delivery − assigned_at son 4 h exactas (%s → %s)', (assigned, estimated) => {
    const elapsed = (parseApiInstant(estimated)?.getTime() ?? NaN) - (parseApiInstant(assigned)?.getTime() ?? NaN)
    expect(elapsed).toBe(4 * 3600 * 1000)
  })

  it('un año menor que 100 se conserva como tal (no se interpreta como 19xx)', () => {
    expect(parseApiInstant('0099-01-01T00:00:00')?.getUTCFullYear()).toBe(99)
  })
})

describe('parseApiInstant: precisión', () => {
  // Precisión conservada: milisegundos (la de Date). Los dígitos de fracción posteriores al tercero
  // (la API puede devolver hasta microsegundos) se descartan por TRUNCAMIENTO, nunca por redondeo.
  it.each([
    ['2026-01-15T15:00:00', 0],
    ['2026-01-15T15:00:00.1', 100],
    ['2026-01-15T15:00:00.12', 120],
    ['2026-01-15T15:00:00.123', 123],
    ['2026-01-15T15:00:00.123456', 123],
    ['2026-01-15T15:00:00.123999', 123],
    ['2026-01-15T15:00:00.999999', 999],
    ['2026-01-15T15:00:00.000001', 0],
  ])('%s conserva %i ms', (text, ms) => {
    const parsed = parseApiInstant(text)
    expect(parsed?.getTime()).toBe(T_2026_01_15_1500Z + ms)
    expect(parsed?.getUTCMilliseconds()).toBe(ms)
  })

  it('seis dígitos: se ve el milisegundo y se pierden los microsegundos', () => {
    expect(parseApiInstant('2026-01-15T15:00:00.123456')?.toISOString()).toBe('2026-01-15T15:00:00.123Z')
  })

  it('dos textos que solo difieren por debajo del milisegundo dan el mismo instante', () => {
    expect(parseApiInstant('2026-01-15T15:00:00.123001')?.getTime()).toBe(
      parseApiInstant('2026-01-15T15:00:00.123999')?.getTime(),
    )
  })

  it('la fracción se interpreta igual con Z, +00:00 y offset', () => {
    const expected = T_2026_01_15_1500Z + 123
    expect(parseApiInstant('2026-01-15T15:00:00.123456Z')?.getTime()).toBe(expected)
    expect(parseApiInstant('2026-01-15T15:00:00.123456+00:00')?.getTime()).toBe(expected)
    expect(parseApiInstant('2026-01-15T10:00:00.123456-05:00')?.getTime()).toBe(expected)
  })
})

describe('parseApiInstant: nulos e inválidos', () => {
  it.each([[null], [undefined]])('%s → null', (value) => {
    expect(parseApiInstant(value)).toBeNull()
  })

  it.each([
    [''],
    ['no es una fecha'],
    ['0000-01-01T00:00:00'], // año cero no admitido por Python datetime
    ['2026-13-01T00:00:00'], // mes 13
    ['2026-02-30T10:00:00'], // día inexistente
    ['2026-02-29T10:00:00'], // 2026 no es bisiesto
    ['2026-01-15T24:00:00'],
    ['2026-01-15T15:60:00'],
    ['2026-01-15T15:00:60'],
    ['2026-01-15T15:00'], // sin segundos: el helper los exige
    ['2026-01-15'], // solo fecha: ambiguo, el helper lo rechaza
    ['2026-01-15 15:00:00'], // separador distinto de T
    ['2026-01-15T15:00:00-05:00Z'], // dos designadores
    ['2026-01-15T15:00:00+24:00'],
    ['2026-01-15T15:00:00+05:60'],
    [' 2026-01-15T15:00:00'],
    ['2026-01-15T15:00:00.'],
    ['2026-01-15T15:00:00z'], // el helper exige la Z mayúscula de ISO 8601
    ['2026-01-15T15:00:00\n'], // salto de línea final
    ['2026-01-15T15:00:00\r'], // retorno de carro final
    ['2026-01-15T15:00:00\u2028'], // separador de línea Unicode
    ['2026-01-15T15:00:00\u2029'], // separador de párrafo Unicode
  ])('%j → null (nunca un Invalid Date)', (text) => {
    expect(parseApiInstant(text)).toBeNull()
  })
})

describe('presentación en America/Bogota con la etiqueta «Hora Colombia»', () => {
  it('constantes del contrato', () => {
    expect(PRESENTATION_TIME_ZONE).toBe('America/Bogota')
    expect(PRESENTATION_ZONE_LABEL).toBe('Hora Colombia')
  })

  it('conserva los cuatro dígitos del año en la presentación', () => {
    const dateTime = formatApiDateTime('0099-01-01T05:00:00')

    // La hora histórica de Bogotá no era UTC-5.
    // Aquí verificamos el formato del año sin imponer una hora moderna.
    expect(dateTime).toMatch(/^01\/01\/0099 \d{2}:\d{2} \(Hora Colombia\)$/)

    expect(formatApiDate('0099-01-01T05:00:00')).toBe('01/01/0099')
  })

  it.each([
    ['sin designador', '2026-01-15T15:00:00'],
    ['con Z', '2026-01-15T15:00:00Z'],
    ['con +00:00', '2026-01-15T15:00:00+00:00'],
    ['con -05:00 y la hora equivalente', '2026-01-15T10:00:00-05:00'],
  ])('%s se presenta como 15/01/2026 10:00 (Hora Colombia)', (_label, text) => {
    expect(formatApiDateTime(text)).toBe('15/01/2026 10:00 (Hora Colombia)')
  })

  it('Bogotá no tiene horario de verano: en julio sigue siendo UTC-5', () => {
    expect(formatApiDateTime('2026-07-15T15:00:00')).toBe('15/07/2026 10:00 (Hora Colombia)')
  })

  it('el día presentado es el de Bogotá, no el día UTC del texto', () => {
    expect(formatApiDateTime('2026-01-16T02:00:00')).toBe('15/01/2026 21:00 (Hora Colombia)')
    expect(formatApiDate('2026-01-16T02:00:00')).toBe('15/01/2026')
  })

  it('medianoche de Bogotá es 00:00 (no 24:00) y el límite de año cruza hacia atrás', () => {
    expect(formatApiDateTime('2026-01-16T05:00:00')).toBe('16/01/2026 00:00 (Hora Colombia)')
    expect(formatApiDateTime('2026-01-01T03:00:00')).toBe('31/12/2025 22:00 (Hora Colombia)')
    expect(formatApiDate('2026-01-01T03:00:00')).toBe('31/12/2025')
  })

  it('los segundos y las fracciones no adelantan el minuto presentado', () => {
    expect(formatApiDateTime('2026-01-15T15:00:59.999999')).toBe('15/01/2026 10:00 (Hora Colombia)')
  })

  it('nulo → null (el componente muestra «—») e inválido → texto de fecha inválida', () => {
    expect(formatApiDateTime(null)).toBeNull()
    expect(formatApiDate(undefined)).toBeNull()
    expect(INVALID_DATE_TEXT).toBe('Fecha inválida')
    expect(formatApiDateTime('basura')).toBe('Fecha inválida')
    expect(formatApiDate('2026-02-30T10:00:00')).toBe('Fecha inválida')
  })
})
