/**
 * Fija la zona horaria del proceso de pruebas ANTES de que Vitest arranque los workers (que la
 * heredan). Sin TZ en el entorno se usa America/Bogota: el contrato del master spec (sección 14)
 * exige comprobar los consumidores con una zona local distinta de UTC. `TZ=Asia/Tokyo npm test`
 * ejecuta con esa zona; `npm run test:tz` recorre la matriz completa.
 */
export default function setup(): void {
  process.env.TZ = process.env.TZ || 'America/Bogota'
  console.log(`[pruebas] zona horaria de ejecución (TZ): ${process.env.TZ}`)
}
