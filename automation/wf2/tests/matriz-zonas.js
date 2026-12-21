'use strict';

// Matriz de zonas horarias de la bateria de logica aislada de WF2 (spec,
// seccion 9 «Fase F2b» y seccion 14: «Zonas horarias»). Ejecuta la bateria
// completa de forma independiente con TZ=UTC, TZ=America/Bogota,
// TZ=America/New_York y TZ=Asia/Tokyo, con el mismo `node` que ejecuta este
// script, y comprueba que no hay pruebas fallidas, canceladas ni omitidas, que
// el numero de pruebas es el mismo en las cuatro zonas y que la huella de los
// resultados (huella.js) es identica. Uso, desde la raiz del repositorio:
//   node automation/wf2/tests/matriz-zonas.js
// Sale con codigo 1 si cualquiera de esas comprobaciones falla.

const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const ZONAS = ['UTC', 'America/Bogota', 'America/New_York', 'Asia/Tokyo'];
const RAIZ = path.join(__dirname, '..', '..', '..');
const DIRECTORIO = 'automation/wf2/tests';
const archivos = fs.readdirSync(__dirname)
  .filter((nombre) => nombre.endsWith('.test.js'))
  .sort()
  .map((nombre) => DIRECTORIO + '/' + nombre);

function leerContador(salida, nombre) {
  const coincidencia = new RegExp('^# ' + nombre + ' (\\d+)$', 'm').exec(salida);
  return coincidencia === null ? null : Number(coincidencia[1]);
}

const resultados = [];
for (const zona of ZONAS) {
  const entorno = Object.assign({}, process.env, { TZ: zona });
  const argumentosDePruebas = ['--test', '--test-reporter=tap'].concat(archivos);
  const inicio = Date.now();
  const pruebas = spawnSync(process.execPath, argumentosDePruebas, {
    cwd: RAIZ, env: entorno, encoding: 'utf8', maxBuffer: 1 << 28
  });
  const duracionMs = Date.now() - inicio;
  const huellaProceso = spawnSync(process.execPath, [DIRECTORIO + '/huella.js'], {
    cwd: RAIZ, env: entorno, encoding: 'utf8'
  });
  const huella = /^HUELLA ([0-9a-f]{64}) (\d+)$/m.exec(huellaProceso.stdout || '');
  const fallidas = (pruebas.stdout.match(/^not ok .*$/gm) || []);
  resultados.push({
    zona,
    codigoDeSalida: pruebas.status,
    pruebas: leerContador(pruebas.stdout, 'tests'),
    superadas: leerContador(pruebas.stdout, 'pass'),
    fallidas: leerContador(pruebas.stdout, 'fail'),
    canceladas: leerContador(pruebas.stdout, 'cancelled'),
    omitidas: leerContador(pruebas.stdout, 'skipped'),
    pendientes: leerContador(pruebas.stdout, 'todo'),
    huella: huella === null ? null : huella[1],
    salidasDeLaHuella: huella === null ? null : Number(huella[2]),
    duracionMs,
    detalleDeFallos: fallidas.slice(0, 20)
  });
}

console.log('Node.js ' + process.version + ' (' + process.platform + ' ' + process.arch + ')');
console.log('Comando por zona: TZ=<zona> node --test --test-reporter=tap ' + DIRECTORIO + '/*.test.js');
console.log('Archivos de prueba (' + archivos.length + '): ' + archivos.map((a) => path.basename(a)).join(', '));
console.log('');
console.log('| Zona | Pruebas | Superadas | Fallidas | Canceladas | Omitidas | Huella de resultados |');
console.log('| --- | ---: | ---: | ---: | ---: | ---: | --- |');
for (const r of resultados) {
  console.log('| ' + r.zona + ' | ' + r.pruebas + ' | ' + r.superadas + ' | ' + r.fallidas + ' | ' + r.canceladas +
    ' | ' + r.omitidas + ' | ' + (r.huella === null ? 'sin huella' : r.huella.slice(0, 16) + '...') + ' |');
}

const problemas = [];
for (const r of resultados) {
  if (r.codigoDeSalida !== 0) problemas.push(r.zona + ': codigo de salida ' + r.codigoDeSalida);
  if (r.pruebas === null || r.pruebas === 0) problemas.push(r.zona + ': no se leyeron pruebas');
  if (r.fallidas !== 0) problemas.push(r.zona + ': ' + r.fallidas + ' pruebas fallidas');
  if (r.canceladas !== 0) problemas.push(r.zona + ': ' + r.canceladas + ' pruebas canceladas');
  if (r.omitidas !== 0) problemas.push(r.zona + ': ' + r.omitidas + ' pruebas omitidas');
  if (r.pruebas !== r.superadas) problemas.push(r.zona + ': superadas distinto de pruebas');
  if (r.huella === null) problemas.push(r.zona + ': sin huella');
  for (const linea of r.detalleDeFallos) problemas.push(r.zona + ': ' + linea);
}
if (new Set(resultados.map((r) => r.pruebas)).size !== 1) problemas.push('el numero de pruebas difiere entre zonas');
if (new Set(resultados.map((r) => r.huella)).size !== 1) problemas.push('la huella de los resultados difiere entre zonas');

console.log('');
console.log('Huella completa (SHA-256 de ' + resultados[0].salidasDeLaHuella + ' salidas): ' + resultados[0].huella);
if (problemas.length > 0) {
  console.log('');
  console.log('PROBLEMAS:');
  for (const problema of problemas) console.log(' - ' + problema);
  process.exit(1);
}
console.log('Resultado: las cuatro zonas ejecutan las mismas ' + resultados[0].pruebas + ' pruebas, todas superadas, con la misma huella de resultados.');
