// @vitest-environment node
/**
 * La guarda de ESLint que impide parsear o presentar timestamps con la zona o el idioma implícitos
 * del navegador (master spec, sección 6) está bajo prueba: si alguien la quita o la debilita, esta
 * prueba falla. Las reglas son sintácticas (ver eslint.config.js): estas pruebas fijan también sus
 * límites a propósito, incluida la prohibición de cualquier `new Date(valor)`.
 */
import path from 'node:path'
import { ESLint } from 'eslint'
import { describe, expect, it } from 'vitest'

const root = path.resolve(import.meta.dirname, '../..')
const eslint = new ESLint({ cwd: root })

const COMPONENT = 'src/components/Probe.tsx'
const HELPER = 'src/lib/utcDate.ts'
const TEST_FILE = 'src/pages/Probe.test.tsx'

async function problems(code: string, relativePath: string) {
  const [result] = await eslint.lintText(code, { filePath: path.join(root, relativePath) })
  // Violaciones de la guarda y directivas eslint-disable sin efecto (señal de una vía de escape mal usada).
  return result.messages.filter((m) => m.ruleId === 'no-restricted-syntax' || /Unused eslint-disable/.test(m.message))
}

describe('guarda ESLint: lo que se rechaza en un componente', () => {
  it.each([
    ['new Date(texto)', 'export const d = (text: string) => new Date(text)\n'],
    ['new Date(texto literal)', "export const d = new Date('2026-01-15T15:00:00')\n"],
    ['new Date(componentes locales)', 'export const d = new Date(2026, 0, 15)\n'],
    // Intencional: la regla es sintáctica y no distingue un epoch de un texto.
    ['new Date(número) (falso positivo aceptado)', 'export const d = (ms: number) => new Date(ms)\n'],
    ['new Date(otro Date) (falso positivo aceptado)', 'export const d = (v: Date) => new Date(v)\n'],
    ['Date.parse(texto)', 'export const d = (text: string) => Date.parse(text)\n'],
  ])('%s', async (_label, code) => {
    const found = await problems(code, COMPONENT)
    expect(found).toHaveLength(1)
    expect(found[0].message).toContain('@/lib/utcDate')
  })

  it.each([
    ['toLocaleDateString()', 'export const d = (v: Date) => v.toLocaleDateString()\n'],
    ['toLocaleTimeString()', "export const d = (v: Date) => v.toLocaleTimeString('es')\n"],
    ['toLocaleString() sin argumentos', 'export const d = (v: Date) => v.toLocaleString()\n'],
    ['toLocaleString(locale)', "export const d = (v: Date) => v.toLocaleString('es-CO')\n"],
    // Intencional: tampoco distingue Date de número; para números existe Intl.NumberFormat.
    ['toLocaleString() sobre un número (falso positivo aceptado)', "export const d = (n: number) => n.toLocaleString('es-CO')\n"],
  ])('%s', async (_label, code) => {
    const found = await problems(code, COMPONENT)
    expect(found).toHaveLength(1)
    expect(found[0].message).toContain('Intl.NumberFormat')
  })

  it.each([
    ['new Intl.DateTimeFormat() sin opciones', 'export const f = new Intl.DateTimeFormat()\n'],
    ['new Intl.DateTimeFormat(locale)', "export const f = new Intl.DateTimeFormat('es-CO')\n"],
    ['new Intl.DateTimeFormat con opciones sin timeZone', "export const f = new Intl.DateTimeFormat('es-CO', { dateStyle: 'short' })\n"],
    ['Intl.DateTimeFormat(...) sin new y sin timeZone', "export const f = Intl.DateTimeFormat('es-CO', { hour: 'numeric' })\n"],
    // La zona debe verse en un literal: no se puede comprobar el contenido de una variable.
    ['new Intl.DateTimeFormat con opciones en una variable', "const options = { timeZone: 'America/Bogota' }\nexport const f = new Intl.DateTimeFormat('es-CO', options)\n"],
  ])('%s', async (_label, code) => {
    const found = await problems(code, COMPONENT)
    expect(found).toHaveLength(1)
    expect(found[0].message).toContain('timeZone')
  })
})

describe('guarda ESLint: lo que se permite', () => {
  it.each([
    ['new Date() sin argumentos', 'export const d = () => new Date()\n'],
    ['Date.now()', 'export const d = () => Date.now()\n'],
    ['new Intl.DateTimeFormat con timeZone explícita', "export const f = new Intl.DateTimeFormat('es-CO', { timeZone: 'America/Bogota', hour: 'numeric' })\n"],
    ['Intl.DateTimeFormat(...) sin new con timeZone explícita', "export const f = Intl.DateTimeFormat('es-CO', { timeZone: 'America/Bogota' })\n"],
    ['timeZone como clave entre comillas', "export const f = new Intl.DateTimeFormat('es-CO', { 'timeZone': 'America/Bogota' })\n"],
    ['timeZone junto a una expansión de opciones', "const base = { hour: 'numeric' as const }\nexport const f = new Intl.DateTimeFormat('es-CO', { ...base, timeZone: 'America/Bogota' })\n"],
    ['Intl.NumberFormat', "export const f = new Intl.NumberFormat('es-CO')\n"],
    ['Intl.DateTimeFormat.supportedLocalesOf', "export const l = Intl.DateTimeFormat.supportedLocalesOf(['es-CO'])\n"],
  ])('%s', async (_label, code) => {
    expect(await problems(code, COMPONENT)).toHaveLength(0)
  })

  it('la vía de escape documentada (eslint-disable-next-line con motivo) funciona y queda a la vista', async () => {
    const code =
      '// eslint-disable-next-line no-restricted-syntax -- epoch en ms, no depende de la zona\n' +
      'export const d = (ms: number) => new Date(ms)\n'
    expect(await problems(code, COMPONENT)).toHaveLength(0)
  })
})

describe('guarda ESLint: exenciones', () => {
  it('el helper central puede construir fechas, pero sigue sujeto al resto de la guarda', async () => {
    expect(await problems('export const d = (text: string) => new Date(text)\n', HELPER)).toHaveLength(0)
    expect(await problems("export const f = new Intl.DateTimeFormat('es-CO')\n", HELPER)).toHaveLength(1)
    expect(await problems('export const d = (v: Date) => v.toLocaleString()\n', HELPER)).toHaveLength(1)
    expect(await problems('export const d = (text: string) => Date.parse(text)\n', HELPER)).toHaveLength(1)
  })

  it('los archivos de prueba quedan exentos', async () => {
    const code =
      "export const a = new Date(2026, 0, 15)\nexport const b = new Intl.DateTimeFormat().resolvedOptions().timeZone\nexport const c = (v: Date) => v.toLocaleString()\n"
    expect(await problems(code, TEST_FILE)).toHaveLength(0)
  })

  it('el helper real cumple la guarda (su Intl.DateTimeFormat declara timeZone)', async () => {
    const [result] = await eslint.lintFiles([path.join(root, HELPER)])
    expect(result.messages.filter((m) => m.ruleId === 'no-restricted-syntax')).toHaveLength(0)
  })
})
