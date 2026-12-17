/**
 * Interpretación y presentación de las fechas que devuelve la API (master spec, sección 6,
 * «Convención temporal de las columnas `timestamp`» y «Presentación y precisión en React»).
 *
 * Contrato:
 * - Todo valor leído es un instante UTC. FastAPI devuelve las fechas no nulas con el sufijo `Z`
 *   (master spec, sección 6, «Serialización de las respuestas HTTP»): es la forma que este código
 *   recibe. Se verificó con una consulta HTTP real al backend Docker reconstruido desde el commit
 *   98d790d: `assigned_at` y `estimated_delivery` terminaban en `Z` y `actual_delivery` era `null`.
 *   Fue una consulta concreta: no demuestra todos los registros ni otros entornos. Con
 *   microsegundos iguales a cero la API puede omitir la fracción.
 *   Un texto SIN designador de zona (dato heredado o fuente externa) se sigue interpretando como
 *   UTC, como exige el spec para esos casos de compatibilidad. Se aceptan también `+00:00` y
 *   cualquier offset `±HH:MM` / `±HHMM`.
 * - NO se usa `new Date(texto)`: JavaScript trata como hora LOCAL un texto sin zona, así que el
 *   instante dependería de la zona del navegador. El instante se calcula a partir de los
 *   componentes del texto. Este archivo es el único lugar de `src` donde se permite construir una
 *   fecha a partir de un valor (la regla de ESLint `no-restricted-syntax` lo impone en el resto).
 * - Precisión conservada: milisegundos, la de `Date`. La API puede devolver hasta microsegundos
 *   (seis dígitos de fracción); los dígitos posteriores al tercero se descartan por TRUNCAMIENTO,
 *   nunca por redondeo. Todo cálculo con el `Date` devuelto usa esa precisión; dos textos que
 *   difieren solo por debajo del milisegundo dan el mismo instante.
 * - Presentación: siempre en `America/Bogota`, indicada de forma explícita al formatear (nunca la
 *   zona local implícita del navegador), a precisión de minuto (los segundos no se muestran ni
 *   adelantan el minuto) y con la etiqueta «Hora Colombia». El resultado no depende de la zona de
 *   ejecución ni del idioma del navegador.
 */

/** Zona en la que React presenta los timestamps (decisión D-2 del master spec). */
export const PRESENTATION_TIME_ZONE = 'America/Bogota'

/** Etiqueta visible que acompaña a las fechas y horas presentadas. */
export const PRESENTATION_ZONE_LABEL = 'Hora Colombia'

/** Texto mostrado cuando el valor existe pero no es una fecha y hora válida. */
export const INVALID_DATE_TEXT = 'Fecha inválida'

// AAAA-MM-DDTHH:MM:SS[.fracción][Z | ±HH:MM | ±HHMM]. Se exigen los segundos (la API siempre los
// emite) y se rechaza lo ambiguo (solo fecha, separador distinto de «T», espacios).
const API_INSTANT =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:?\d{2})?$/

/**
 * Interpreta un texto de fecha y hora de la API como un instante.
 *
 * Devuelve `null` si el valor es `null`/`undefined` (campo ausente) o si no es una fecha y hora
 * válida (formato distinto, fecha inexistente como el 30 de febrero, hora 24, offset fuera de
 * rango). Nunca devuelve un `Invalid Date`.
 */
export function parseApiInstant(value: string | null | undefined): Date | null {
  if (value === null || value === undefined) return null
  const match = API_INSTANT.exec(value)
  if (match === null || match[0] !== value) return null

  const [, y, mo, d, h, mi, s, fraction, zone] = match
  const year = Number(y)
  if (year === 0) return null

  const month = Number(mo)
  const day = Number(d)
  const hour = Number(h)
  const minute = Number(mi)
  const second = Number(s)
  const milliseconds = fraction === undefined ? 0 : Number(fraction.slice(0, 3).padEnd(3, '0'))

  // Sin designador (zone indefinido) o `Z`: UTC. Con offset, el texto está en esa hora local y
  // el instante UTC es la hora menos el offset.
  let offsetMinutes = 0
  if (zone !== undefined && zone !== 'Z') {
    const digits = zone.slice(1).replace(':', '')
    const offsetHours = Number(digits.slice(0, 2))
    const offsetRest = Number(digits.slice(2))
    if (offsetHours > 23 || offsetRest > 59) return null
    offsetMinutes = (zone[0] === '-' ? -1 : 1) * (offsetHours * 60 + offsetRest)
  }

  // Los componentes se asignan en UTC (setUTC*): ninguna zona local interviene. Se parte de
  // `new Date(0)` y se usa setUTCFullYear para que un año menor que 100 no se lea como 19xx.
  const instant = new Date(0)
  instant.setUTCFullYear(year, month - 1, day)
  instant.setUTCHours(hour, minute, second, milliseconds)
  // Date desborda en silencio las fechas inexistentes (30 de febrero → 2 de marzo, hora 24 → día
  // siguiente): si algún componente cambió, el texto no era una fecha real.
  if (
    instant.getUTCFullYear() !== year ||
    instant.getUTCMonth() !== month - 1 ||
    instant.getUTCDate() !== day ||
    instant.getUTCHours() !== hour ||
    instant.getUTCMinutes() !== minute ||
    instant.getUTCSeconds() !== second
  ) {
    return null
  }
  return new Date(instant.getTime() - offsetMinutes * 60_000)
}

// Un solo formateador con la zona explícita. `en-US` se usa para obtener partes numéricas
// (dígitos latinos); el orden y los separadores se componen manualmente, por lo que no dependen
// del locale del navegador. La conversión de America/Bogota sí depende de las reglas de zona
// horaria disponibles en Intl/ICU en el entorno de ejecución.
// `hourCycle: 'h23'` evita «24:00» a medianoche.
const PRESENTATION_FORMAT = new Intl.DateTimeFormat('en-US', {
  timeZone: PRESENTATION_TIME_ZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

function presentationParts(instant: Date): Record<string, string> {
  const parts: Record<string, string> = {}
  for (const part of PRESENTATION_FORMAT.formatToParts(instant)) parts[part.type] = part.value
  return parts
}

/**
 * Fecha y hora en `America/Bogota` como `DD/MM/AAAA HH:MM (Hora Colombia)`.
 * `null`/`undefined` → `null` (el componente decide qué mostrar para un campo ausente);
 * valor no válido → `INVALID_DATE_TEXT`.
 */
export function formatApiDateTime(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null
  const instant = parseApiInstant(value)
  if (instant === null) return INVALID_DATE_TEXT
  const p = presentationParts(instant)
  const year = p.year.padStart(4, '0')
  return `${p.day}/${p.month}/${year} ${p.hour}:${p.minute} (${PRESENTATION_ZONE_LABEL})`
}

/**
 * Solo el día calendario de `America/Bogota` como `DD/MM/AAAA` (sin etiqueta: quien la muestra
 * rotula la columna con «Hora Colombia»). Mismas reglas de nulos e inválidos que `formatApiDateTime`.
 */
export function formatApiDate(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null
  const instant = parseApiInstant(value)
  if (instant === null) return INVALID_DATE_TEXT
  const p = presentationParts(instant)
  const year = p.year.padStart(4, '0')
  return `${p.day}/${p.month}/${year}`
}
