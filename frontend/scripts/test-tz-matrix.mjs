#!/usr/bin/env node
/**
 * Matriz de zonas horarias (master spec, sección 14): ejecuta TODA la batería de Vitest una vez por
 * zona y, además, compara entre zonas el DOM renderizado de una misma entrada temporal canónica.
 *
 *   npm run test:tz                      # zonas por defecto
 *   npm run test:tz -- Asia/Tokyo UTC    # zonas explícitas
 *
 * Sale con código distinto de 0 si:
 *  - falla alguna prueba, o falla el arranque de Vitest, en alguna zona, o alguna prueba se omite (skip/todo);
 *  - el número de pruebas no es el mismo en todas las zonas;
 *  - falta, en cualquier zona, la huella de DOM de OrdersTable o de OrderDetail (ambas son obligatorias);
 *  - la huella de cualquier componente difiere entre zonas.
 * No usa dependencias externas.
 */
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const vitestBin = path.join(root, 'node_modules', 'vitest', 'vitest.mjs')

// UTC es el control; Bogotá es la zona del contrato (UTC-5 sin DST); Nueva York tiene DST (UTC-5 en
// enero, UTC-4 en julio) y es la zona por defecto de n8n; Tokio tiene offset positivo (UTC+9).
const DEFAULT_ZONES = ['UTC', 'America/Bogota', 'America/New_York', 'Asia/Tokyo']
// Huellas que las pruebas de componentes DEBEN registrar (recordDom) en cada zona.
const REQUIRED_FINGERPRINTS = ['OrdersTable', 'OrderDetail']
const zones = process.argv.slice(2).length > 0 ? process.argv.slice(2) : DEFAULT_ZONES

const work = mkdtempSync(path.join(tmpdir(), 'cargoflow-tz-'))
const domDir = path.join(work, 'dom')

function runZone(zone) {
  const outputFile = path.join(work, `${zone.replaceAll('/', '_')}.json`)
  const run = spawnSync(
    process.execPath,
    [vitestBin, 'run', '--reporter=json', `--outputFile=${outputFile}`],
    { cwd: root, env: { ...process.env, TZ: zone, TZ_DOM_OUT: domDir }, encoding: 'utf8' },
  )
  let report = null
  try {
    report = JSON.parse(readFileSync(outputFile, 'utf8'))
  } catch {
    // Sin JSON (fallo de arranque): se informa como ejecución fallida.
  }
  const failedNames = report
    ? report.testResults.flatMap((file) =>
        file.assertionResults.filter((a) => a.status !== 'passed').map((a) => a.fullName),
      )
    : []
  return {
    zone,
    exit: run.status, // null si el proceso murió por señal o no pudo arrancar
    total: report?.numTotalTests ?? 0,
    passed: report?.numPassedTests ?? 0,
    failed: report?.numFailedTests ?? 0,
    failedNames,
  }
}

try {
  const results = zones.map(runZone)

  // Huellas de DOM registradas: <nombre>__<zona>.html. Si ninguna prueba llegó a registrar nada,
  // el directorio ni siquiera existe: eso es un fallo de la matriz, no una excepción.
  const files = existsSync(domDir) ? readdirSync(domDir).sort() : []
  const byName = new Map()
  for (const file of files) {
    const [name, zonePart] = file.replace(/\.html$/, '').split('__')
    const html = readFileSync(path.join(domDir, file), 'utf8')
    const entry = byName.get(name) ?? []
    entry.push({ zone: zonePart, hash: createHash('sha256').update(html).digest('hex').slice(0, 12) })
    byName.set(name, entry)
  }

  console.log('\nMatriz de zonas horarias')
  console.log('zona                 salida  pruebas  pasan  fallan')
  for (const r of results) {
    console.log(
      `${r.zone.padEnd(20)} ${String(r.exit).padEnd(7)} ${String(r.total).padEnd(8)} ${String(r.passed).padEnd(6)} ${r.failed}`,
    )
    for (const name of r.failedNames.slice(0, 10)) console.log(`  ✗ ${name}`)
    if (r.failedNames.length > 10) console.log(`  … y ${r.failedNames.length - 10} más`)
  }

  let domOk = true
  console.log('\nDOM por entrada canónica (hash sha256 truncado)')
  const names = [...new Set([...REQUIRED_FINGERPRINTS, ...byName.keys()])]
  for (const name of names) {
    const entries = byName.get(name) ?? []
    // El nombre de archivo sustituye «/» por «_» (no es reversible: «New_York» tiene un «_» real),
    // así que se compara contra el nombre de archivo esperado de cada zona.
    const present = new Set(entries.map((e) => e.zone))
    const missing = zones.filter((z) => !present.has(z.replaceAll('/', '_')))
    const same = new Set(entries.map((e) => e.hash)).size === 1
    const ok = missing.length === 0 && same
    if (!ok) domOk = false
    const verdict = ok
      ? 'IGUAL en todas las zonas'
      : missing.length > 0
        ? `FALTA la huella en: ${missing.join(', ')}`
        : 'DIFIERE entre zonas'
    console.log(`${name.padEnd(28)} ${verdict}`)
    for (const e of entries) console.log(`  ${e.zone.padEnd(20)} ${e.hash}`)
  }

  // `passed === total` además de `failed === 0`: una prueba omitida (skip/todo) cuenta en el total pero
  // no como fallida, y una zona que omite pruebas no puede dar el contrato por comprobado.
  const testsOk = results.every((r) => r.exit === 0 && r.failed === 0 && r.total > 0 && r.passed === r.total)
  const sameCount = new Set(results.map((r) => r.total)).size === 1
  if (!sameCount) console.log('\nEl número de pruebas ejecutadas NO es el mismo en todas las zonas.')
  console.log(
    `\nResultado: pruebas ${testsOk && sameCount ? 'OK' : 'FALLAN'} · DOM entre zonas ${domOk ? 'OK' : 'FALLA'}`,
  )
  process.exitCode = testsOk && sameCount && domOk ? 0 : 1
} finally {
  rmSync(work, { recursive: true, force: true })
}
