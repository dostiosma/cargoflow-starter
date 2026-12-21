'use strict';

// Autoverificacion del oraculo independiente (spec, seccion 14, «Reloj
// inyectado y oraculo independiente»): el oraculo se contrasta con los valores
// literales de la tabla de la seccion 14, con los instantes calculados con
// Python y con Date.UTC (un tercer metodo, solo en esta prueba y solo en UTC).
// Esta prueba no importa wf2-logic.js ni el harness de fragmentos.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const oraculo = require('./oraculo');
const { ACEPTADAS, RECHAZADAS } = require('./casos-fechas');

const HORA_US = 3600000000n;

test('el oraculo no importa wf2-logic.js ni el harness de fragmentos', () => {
  const codigo = fs.readFileSync(path.join(__dirname, 'oraculo.js'), 'utf8');
  assert.ok(!/require\(\s*['"][^'"]*wf2-logic/.test(codigo));
  assert.ok(!/require\(\s*['"]\.\/harness/.test(codigo));
  assert.ok(!/require\(\s*['"]node:vm['"]/.test(codigo));
  assert.ok(!/\bDate\b/.test(codigo.replace(/\/\/.*$/gm, '')), 'el oraculo no usa Date');
});

test('el oraculo reproduce la tabla de scores de la seccion 14 con valores literales', () => {
  const tabla = {
    0: ['0.0', '0.0', '0.2'],
    2: ['0.4', '0.4', '0.6'],
    4: ['0.8', '0.8', '1.0'],
    6: ['1.0', '1.0', '1.0']
  };
  const base = 1768478400000000n;
  for (const [horas, valores] of Object.entries(tabla)) {
    ['normal', 'high', 'critical'].forEach((priority, i) => {
      const texto = oraculo.textoDelScore(base, base + 4n * HORA_US, base + BigInt(horas) * HORA_US, priority);
      assert.ok(Math.abs(Number(texto) - Number(valores[i])) <= 1e-9, horas + ' h ' + priority);
      assert.match(texto, /^[01]\.\d{15}$/);
    });
  }
});

test('el oraculo da 0.700000000000000 en la frontera de 3.5 h y respeta el half-up del digito 16', () => {
  const base = 0n;
  assert.equal(oraculo.textoDelScore(base, 4n * HORA_US, 7n * HORA_US / 2n, 'normal'), '0.700000000000000');
  assert.equal(oraculo.textoDelScore(0n, 1600000000000000n, 1n, 'normal'), '0.000000000000001');
  assert.equal(oraculo.textoDelScore(0n, 1600000000000001n, 1n, 'normal'), '0.000000000000000');
  assert.equal(oraculo.textoDelScore(0n, 12n, 5n, 'normal'), '0.333333333333333');
  assert.equal(oraculo.textoDelScore(0n, 6n, 5n, 'normal'), '0.666666666666667');
  assert.equal(oraculo.textoDelScore(0n, 2000000000000000n, 2499999999999999n, 'normal'), '1.000000000000000');
});

test('la division larga del oraculo coincide con la formula entera del spec (dos metodos, mismo decimal)', () => {
  function porFormula(E, T, critico) {
    const N = 4n * E + (critico ? T : 0n);
    const D = 5n * T;
    if (N >= D) return '1.000000000000000';
    const q = (2n * N * 10n ** 15n + D) / (2n * D);
    const digitos = q.toString().padStart(16, '0');
    return digitos.slice(0, -15) + '.' + digitos.slice(-15);
  }
  for (let T = 1n; T <= 60n; T++) {
    for (let E = 0n; E <= 90n; E++) {
      for (const critico of [false, true]) {
        assert.equal(oraculo.textoDelScore(0n, T, E, critico ? 'critical' : 'normal'), porFormula(E, T, critico),
          'E=' + E + ' T=' + T + ' critico=' + critico);
      }
    }
  }
});

test('el oraculo interpreta las fechas igual que Python en todos los casos de casos-fechas.js', () => {
  for (const [texto, us] of ACEPTADAS) {
    assert.equal(String(oraculo.instanteDeTexto(texto)), us, texto);
  }
  for (const [descripcion, valor] of RECHAZADAS) {
    assert.equal(oraculo.instanteDeTexto(valor), null, descripcion);
  }
});

test('el oraculo coincide con Date.UTC (tercer metodo) en 20000 fechas UTC de precision de milisegundos', () => {
  let estado = 12345;
  const siguiente = () => {
    estado = (Math.imul(estado, 1103515245) + 12345) >>> 0;
    return estado / 4294967296;
  };
  const entero = (a, b) => a + Math.floor(siguiente() * (b - a + 1));
  for (let i = 0; i < 20000; i++) {
    const anio = entero(1, 9999);
    const mes = entero(1, 12);
    const dia = entero(1, 28);
    const hora = entero(0, 23);
    const minuto = entero(0, 59);
    const segundo = entero(0, 59);
    const ms = entero(0, 999);
    const fecha = new Date(0);
    fecha.setUTCFullYear(anio, mes - 1, dia);
    fecha.setUTCHours(hora, minuto, segundo, ms);
    const texto = String(anio).padStart(4, '0') + '-' + String(mes).padStart(2, '0') + '-' +
      String(dia).padStart(2, '0') + 'T' + String(hora).padStart(2, '0') + ':' + String(minuto).padStart(2, '0') +
      ':' + String(segundo).padStart(2, '0') + '.' + String(ms).padStart(3, '0') + 'Z';
    assert.equal(oraculo.instanteDeTexto(texto), BigInt(fecha.getTime()) * 1000n, texto);
  }
});

test('el oraculo de validacion produce las estructuras del contrato en un caso resuelto a mano', () => {
  const lista = [
    { id: '00000000-0000-4000-8000-000000000001', assigned_at: '2026-01-15T12:00:00Z', estimated_delivery: '2026-01-15T16:00:00Z', priority: 'critical' },
    { id: '00000000-0000-4000-8000-000000000002', assigned_at: null, estimated_delivery: '2026-01-15T16:00:00Z', priority: 'normal' }
  ];
  const esperado = oraculo.validacionEsperada({
    referencia_us: '1768489200000000',
    consulta: { tipo: 'respuesta', codigo_http: 200, cuerpo: lista }
  });
  assert.deepEqual(esperado, {
    accion: 'continuar',
    recibidos: 2,
    omitidos: 1,
    para_calcular: [{
      shipment_id: '00000000-0000-4000-8000-000000000001',
      asignado_us: '1768478400000000',
      estimado_us: '1768492800000000',
      priority: 'critical',
      referencia_us: '1768489200000000'
    }],
    registros: [{
      etapa: 'validacion',
      shipment_id: '00000000-0000-4000-8000-000000000002',
      categoria: 'omitido_por_datos',
      motivo: 'assigned_at_no_interpretable',
      accion: 'omitir'
    }]
  });
});

test('el oraculo de clasificacion asigna la categoria y la accion de las tablas del spec', () => {
  const esperado = {
    400: ['estado_cambiado', 'continuar'],
    404: ['shipment_inexistente', 'continuar'],
    422: ['error_de_contrato', 'detener'],
    500: ['resultado_incierto', 'detener'],
    502: ['resultado_incierto', 'detener'],
    599: ['resultado_incierto', 'detener'],
    503: ['resultado_inesperado', 'detener'],
    401: ['resultado_inesperado', 'detener'],
    403: ['resultado_inesperado', 'detener'],
    301: ['resultado_inesperado', 'detener'],
    409: ['resultado_inesperado', 'detener'],
    204: ['resultado_inesperado', 'detener']
  };
  for (const [codigo, [categoria, accion]] of Object.entries(esperado)) {
    assert.deepEqual(oraculo.categoriaPatchPorCodigo(Number(codigo)), [categoria, accion], codigo);
  }
});
