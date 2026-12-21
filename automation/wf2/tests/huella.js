'use strict';

// Huella de los resultados de la logica de WF2: ejecuta una bateria fija
// (fechas, listas, calculos y clasificaciones) sobre los fragmentos de
// ../wf2-logic.js y calcula el SHA-256 del JSON de todas las salidas. La
// matriz de zonas (matriz-zonas.js) la ejecuta con cada TZ y exige la misma
// huella en las cuatro: «el resultado debe ser identico en las cuatro zonas»
// (spec, seccion 14: «Zonas horarias»). Imprime: HUELLA <sha256> <salidas>.

const crypto = require('node:crypto');

const { cargarFragmento, envio, respuesta, fallo, uuid, crearPrng, REFERENCIA_US } = require('./harness');
const { ACEPTADAS, RECHAZADAS, MAXIMO_US } = require('./casos-fechas');

const validacion = cargarFragmento('validacion').funciones;
const calculo = cargarFragmento('calculo').funciones;
const clasificacion = cargarFragmento('clasificacion').funciones;

const salidas = [];
const registrar = (valor) => salidas.push(JSON.parse(JSON.stringify(valor)));

// 1. referencia con relojes controlados
for (const milisegundos of [0, 1, 1768489200000, 1797638400123, 9007199254740991, 8640000000000000, -62135596800000]) {
  registrar(cargarFragmento('referencia', { reloj: [milisegundos] }).funciones.referencia());
}

// 2. gramatica de fechas como assigned_at y como estimated_delivery
const comoAsignado = (valor) => validacion.validar({
  referencia_us: MAXIMO_US,
  consulta: respuesta(200, [envio(1, { assigned_at: valor, estimated_delivery: '9999-12-31T23:59:59.999999Z' })])
});
const comoEstimado = (valor) => validacion.validar({
  referencia_us: MAXIMO_US,
  consulta: respuesta(200, [envio(1, { assigned_at: '0001-01-01T00:00:00Z', estimated_delivery: valor })])
});
for (const [texto] of ACEPTADAS) {
  registrar(comoAsignado(texto));
  registrar(comoEstimado(texto));
}
for (const [, valor] of RECHAZADAS) {
  registrar(comoAsignado(valor));
  registrar(comoEstimado(valor));
}

// 3. listas de Shipments
const prng = crearPrng(20261220);
for (let i = 0; i < 400; i++) {
  const longitud = prng.entero(0, 6);
  const lista = [];
  for (let n = 1; n <= longitud; n++) {
    lista.push(envio(n * 7 + i, {
      assigned_at: prng.elegir(['2026-01-15T12:00:00Z', '2026-01-15T15:00:00Z', '2026-01-15T15:00:00.000001Z', null, 'x', '2026-01-15T07:00:00-05:00', '2026-03-08T02:30:00']),
      estimated_delivery: prng.elegir(['2026-01-15T16:00:00Z', '2026-01-15T12:00:00Z', null, '2026-01-15T19:00:00.5+01:00']),
      priority: prng.elegir(['normal', 'high', 'critical', 'urgent', null])
    }));
  }
  registrar(validacion.validar({ referencia_us: REFERENCIA_US, consulta: respuesta(200, lista) }));
}
for (const consulta of [fallo('timeout'), fallo('comunicacion'), respuesta(503, null), respuesta(200, null), respuesta(200, [envio(1), envio(1)])]) {
  registrar(validacion.validar({ referencia_us: REFERENCIA_US, consulta }));
}

// 4. calculo
for (let T = 1n; T <= 25n; T++) {
  for (let E = 0n; E <= 35n; E++) {
    for (const priority of ['normal', 'critical']) {
      registrar(calculo.calcular({
        shipment_id: uuid(1), asignado_us: '-62135596800000000', estimado_us: (-62135596800000000n + T).toString(),
        priority, referencia_us: (-62135596800000000n + E).toString()
      }));
    }
  }
}

// 5. clasificacion
for (let codigo = -5; codigo <= 999; codigo++) {
  registrar(clasificacion.clasificar({
    shipment_id: uuid(1), delay_risk_score_enviado: 0.6,
    llamada: respuesta(codigo, codigo === 200 ? { id: uuid(1), delay_risk_score: 0.6 } : null)
  }));
}
for (const tipoDeFallo of ['timeout', 'comunicacion']) {
  registrar(clasificacion.clasificar({ shipment_id: uuid(1), delay_risk_score_enviado: 0.6, llamada: fallo(tipoDeFallo) }));
}
registrar(clasificacion.resumir({ recibidos: 3, omitidos: 1, resultados: [
  clasificacion.clasificar({ shipment_id: uuid(1), delay_risk_score_enviado: 0.6, llamada: respuesta(200, { id: uuid(1), delay_risk_score: 0.6 }) }),
  clasificacion.clasificar({ shipment_id: uuid(2), delay_risk_score_enviado: 0.6, llamada: respuesta(404, null) })
] }));

const huella = crypto.createHash('sha256').update(JSON.stringify(salidas)).digest('hex');
console.log('HUELLA ' + huella + ' ' + salidas.length);
