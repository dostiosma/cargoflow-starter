'use strict';

// Fragmento `referencia` (spec, seccion 9: «Fragmento `referencia`»; seccion
// 14: «Reloj controlado»). Date.now se sustituye por un espia; cualquier otro
// uso de Date lanza un error y queda registrado.

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, leerDelContexto, llamar } = require('./harness');
const { referenciaEsperada } = require('./oraculo');

function conReloj(valores) {
  return cargarFragmento('referencia', { reloj: valores });
}

test('con Date.now() igual a 1797638400123 devuelve "1797638400123000" (ejemplo obligatorio)', () => {
  const { funciones, contexto } = conReloj([1797638400123]);
  const salida = llamar(funciones.referencia);
  assert.deepEqual(salida, { referencia_us: '1797638400123000' });
  assert.equal(typeof salida.referencia_us, 'string');
});

test('lee el reloj exactamente una vez por llamada y no usa ninguna otra parte de Date', () => {
  const { funciones, contexto } = conReloj([1797638400123]);
  llamar(funciones.referencia);
  assert.equal(leerDelContexto(contexto, 'globalThis.__llamadasANow'), 1);
  assert.deepEqual(leerDelContexto(contexto, 'globalThis.__usosDeDate'), []);
});

test('cada llamada lee el reloj una vez y devuelve el valor de esa lectura', () => {
  const valores = [1000, 1000.0, 1797638400123, 1797638400124];
  const { funciones, contexto } = conReloj(valores);
  const resultados = valores.map(() => llamar(funciones.referencia).referencia_us);
  assert.deepEqual(resultados, ['1000000', '1000000', '1797638400123000', '1797638400124000']);
  assert.equal(leerDelContexto(contexto, 'globalThis.__llamadasANow'), 4);
});

test('el resultado es la cadena decimal de Date.now() * 1000 en BigInt, sin perdida de precision', () => {
  const casos = [
    [0, '0'],
    [1, '1000'],
    [999, '999000'],
    [1768489200000, '1768489200000000'],
    // 2^53 - 1: multiplicar en Number antes de BigInt perderia precision.
    [9007199254740991, '9007199254740991000'],
    // Maximo valor de tiempo de Date.
    [8640000000000000, '8640000000000000000'],
    [-1, '-1000'],
    [-62135596800000, '-62135596800000000']
  ];
  for (const [milisegundos, esperado] of casos) {
    const { funciones } = conReloj([milisegundos]);
    assert.deepEqual(llamar(funciones.referencia), { referencia_us: esperado }, String(milisegundos));
    assert.deepEqual(referenciaEsperada(milisegundos), { referencia_us: esperado }, 'oraculo ' + milisegundos);
  }
});

test('la salida tiene exactamente la propiedad referencia_us, en formato de instante', () => {
  const { funciones } = conReloj([1797638400123]);
  const salida = llamar(funciones.referencia);
  assert.deepEqual(Object.keys(salida), ['referencia_us']);
  assert.match(salida.referencia_us, /^(0|-?[1-9][0-9]*)$/);
});

test('ignora cualquier argumento: no usa el item del Schedule Trigger', () => {
  const { funciones } = conReloj([1797638400123]);
  const salida = funciones.referencia({ referencia_us: '1', consulta: null });
  assert.deepEqual(JSON.parse(JSON.stringify(salida)), { referencia_us: '1797638400123000' });
});

test('un milisegundo mas en el reloj suma exactamente 1000 microsegundos', () => {
  const { funciones } = conReloj([1797638400123, 1797638400124]);
  const a = BigInt(llamar(funciones.referencia).referencia_us);
  const b = BigInt(llamar(funciones.referencia).referencia_us);
  assert.equal(b - a, 1000n);
});
