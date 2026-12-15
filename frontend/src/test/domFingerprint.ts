import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'

/**
 * Registra el DOM renderizado de una entrada temporal canónica para compararlo ENTRE zonas de
 * ejecución. Solo escribe cuando `TZ_DOM_OUT` está definida (la define `npm run test:tz`, que luego
 * compara los archivos de todas las zonas). Fuera de la matriz no hace nada.
 */
export function recordDom(name: string, html: string): void {
  const dir = process.env.TZ_DOM_OUT
  if (!dir) return
  mkdirSync(dir, { recursive: true })
  const zone = (process.env.TZ ?? 'sin-TZ').replaceAll('/', '_')
  writeFileSync(path.join(dir, `${name}__${zone}.html`), html, 'utf8')
}
