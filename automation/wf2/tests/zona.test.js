'use strict';

// Evidencia de que la zona horaria pedida a cada ejecucion de la bateria es la
// que realmente tiene el proceso (spec, seccion 9 «Fase F2b» y seccion 14:
// «Zonas horarias»). La bateria completa se ejecuta con TZ=UTC,
// TZ=America/Bogota, TZ=America/New_York y TZ=Asia/Tokyo (matriz-zonas.js).
// Sin TZ, esta prueba se omite: una ejecucion normal usa la zona del sistema.

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, llamar, envio, respuesta } = require('./harness');

// Desfase de getTimezoneOffset() (minutos al oeste de UTC) en enero y en julio de 2026.
const DESFASES = {
  UTC: { enero: 0, julio: 0 },
  'America/Bogota': { enero: 300, julio: 300 },
  'America/New_York': { enero: 300, julio: 240 },
  'Asia/Tokyo': { enero: -540, julio: -540 }
};

const zona = process.env.TZ;
const omitir = zona === undefined ? 'sin TZ: ejecucion con la zona del sistema' : false;

test('la zona del proceso es la pedida en TZ y tiene el desfase esperado', { skip: omitir }, () => {
  assert.ok(Object.prototype.hasOwnProperty.call(DESFASES, zona), 'zona no prevista: ' + zona);
  assert.equal(Intl.DateTimeFormat().resolvedOptions().timeZone, zona);
  assert.equal(new Date(2026, 0, 15, 15, 0, 0).getTimezoneOffset(), DESFASES[zona].enero);
  assert.equal(new Date(2026, 6, 15, 15, 0, 0).getTimezoneOffset(), DESFASES[zona].julio);
});

test('en las zonas distintas de UTC, new Date(texto sin designador) cambia el instante: la logica no lo usa', { skip: omitir }, () => {
  const textoSinDesignador = '2026-01-15T15:00:00';
  const instanteUtcMs = 1768489200000;
  const interpretadoPorDate = new Date(textoSinDesignador).getTime();
  const { funciones } = cargarFragmento('validacion');
  const salida = llamar(funciones.validar, {
    referencia_us: '1768489200000000',
    consulta: respuesta(200, [envio(1, { assigned_at: textoSinDesignador, estimated_delivery: '2026-01-15T19:00:00Z' })])
  });
  // La gramatica de WF2 interpreta el texto sin designador como UTC en cualquier zona.
  assert.equal(salida.para_calcular[0].asignado_us, '1768489200000000');
  if (zona === 'UTC') {
    assert.equal(interpretadoPorDate, instanteUtcMs);
  } else {
    assert.notEqual(interpretadoPorDate, instanteUtcMs, 'Date habria dado otro instante en ' + zona);
    assert.equal(instanteUtcMs - interpretadoPorDate, -DESFASES[zona].enero * 60000);
  }
});

test('textos locales ambiguos o inexistentes por horario de verano se interpretan como UTC en cualquier zona', () => {
  const { funciones } = cargarFragmento('validacion');
  const asignado = (texto) => llamar(funciones.validar, {
    referencia_us: '253402300799999999',
    consulta: respuesta(200, [envio(1, { assigned_at: texto, estimated_delivery: '9999-12-31T23:59:59.999999Z' })])
  }).para_calcular[0].asignado_us;
  assert.equal(asignado('2026-03-08T02:30:00'), '1772937000000000'); // hueco en America/New_York
  assert.equal(asignado('2026-11-01T01:30:00'), '1793496600000000'); // hora repetida en America/New_York
  assert.equal(asignado('2026-03-29T02:30:00'), '1774751400000000'); // hueco en Europa
  assert.equal(asignado('2026-10-25T02:30:00'), '1792895400000000'); // hora repetida en Europa
});
