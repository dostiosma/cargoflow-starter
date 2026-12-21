'use strict';

// Pasadas completas sobre el harness de pasada.js (no es n8n): accion de
// detencion y ausencia de PATCH adicionales, resumen e invariantes (spec,
// seccion 9: «Resumen de la pasada» y «Categorias y acciones»; seccion 14:
// «Ningun PATCH adicional despues de una accion de detencion», «Resumen» y
// «Lista vacia» / «Todos omitidos»).

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, leerDelContexto, envio, respuesta, fallo, uuid, crearPrng, REFERENCIA_US } = require('./harness');
const { simularPasada } = require('./pasada');
const { puntuacionEsperada, clasificacionEsperada } = require('./oraculo');
const { afirmarResumen } = require('./contratos');

const cargados = {
  referencia: cargarFragmento('referencia', { reloj: [1768489200000] }),
  validacion: cargarFragmento('validacion'),
  calculo: cargarFragmento('calculo'),
  clasificacion: cargarFragmento('clasificacion')
};
const funciones = Object.assign({},
  cargados.validacion.funciones, cargados.calculo.funciones, cargados.clasificacion.funciones);

// Respuesta 200 correcta del PATCH para la peticion recibida.
const okDe = (peticion) => respuesta(200, { id: peticion.shipment_id, delay_risk_score: peticion.cuerpo.delay_risk_score });

function pasada(lista, responderPatch, opciones) {
  const consulta = opciones && opciones.consulta ? opciones.consulta : respuesta(200, lista);
  return simularPasada(funciones, { referencia_us: REFERENCIA_US, consulta, responderPatch });
}

// Responder que devuelve respuestas segun la posicion y registra el orden de llamadas.
function responderPorPosicion(respuestas) {
  const llamadas = [];
  const responder = (peticion, indice) => {
    assert.equal(indice, llamadas.length, 'los PATCH se envian de uno en uno y en orden');
    llamadas.push(peticion.shipment_id);
    const dada = respuestas[indice];
    return typeof dada === 'function' ? dada(peticion) : (dada === undefined ? okDe(peticion) : dada);
  };
  responder.llamadas = llamadas;
  return responder;
}

const LISTA_DE_CINCO = [1, 2, 3, 4, 5].map((n) => envio(n, n === 2 ? { priority: 'critical' } : {}));

// ---------------------------------------------------------------------------
// Pasada correcta
// ---------------------------------------------------------------------------

test('pasada con 7 recibidos, 2 omitidos y 5 PATCH (3 actualizados, un 400 y un 404): resumen e invariantes', () => {
  const lista = [
    envio(1), envio(2, { assigned_at: null }), envio(3, { priority: 'critical' }), envio(4),
    envio(5, { priority: 'urgent' }), envio(6, { priority: 'high' }), envio(7)
  ];
  const responder = responderPorPosicion([undefined, respuesta(400, null), undefined, respuesta(404, null), undefined]);
  const resultado = pasada(lista, responder);
  assert.equal(resultado.estado, 'correcta');
  assert.deepEqual(resultado.resumen, { recibidos: 7, omitidos: 2, patch_intentados: 5, actualizados: 3 });
  afirmarResumen(resultado.resumen);
  assert.equal(resultado.resumen.recibidos, resultado.resumen.omitidos + resultado.resumen.patch_intentados);
  assert.equal(resultado.peticiones.length, 5);
  assert.deepEqual(resultado.peticiones.map((p) => p.shipment_id), [uuid(1), uuid(3), uuid(4), uuid(6), uuid(7)]);
  // 2 registros de omision + 5 resultados de PATCH.
  assert.equal(resultado.registros.length, 7);
  assert.deepEqual(resultado.registros.filter((r) => r.etapa === 'validacion').map((r) => r.shipment_id), [uuid(2), uuid(5)]);
});

test('el resumen es un objeto separado de registros, y registros no lo contiene', () => {
  const resultado = pasada(LISTA_DE_CINCO, responderPorPosicion([]));
  assert.deepEqual(Object.keys(resultado.resumen).sort(), ['actualizados', 'omitidos', 'patch_intentados', 'recibidos']);
  for (const registro of resultado.registros) {
    assert.ok(!('patch_intentados' in registro));
  }
  assert.ok(!JSON.stringify(resultado.registros).includes('patch_intentados'));
});

test('el cuerpo del PATCH solo lleva delay_risk_score, con el numero que calcula el oraculo', () => {
  const resultado = pasada(LISTA_DE_CINCO, responderPorPosicion([]));
  const esperados = [0.6, 0.8, 0.6, 0.6, 0.6]; // 3 h de 4 h: normal 0.6; critical 0.8
  resultado.peticiones.forEach((peticion, i) => {
    assert.deepEqual(Object.keys(peticion), ['shipment_id', 'cuerpo']);
    assert.deepEqual(Object.keys(peticion.cuerpo), ['delay_risk_score']);
    assert.equal(typeof peticion.cuerpo.delay_risk_score, 'number');
    assert.equal(peticion.cuerpo.delay_risk_score, esperados[i]);
    assert.equal(peticion.cuerpo.delay_risk_score, puntuacionEsperada({
      shipment_id: peticion.shipment_id,
      asignado_us: '1768478400000000',
      estimado_us: '1768492800000000',
      referencia_us: REFERENCIA_US,
      priority: i === 1 ? 'critical' : 'normal'
    }).delay_risk_score);
  });
});

test('una lista vacia es una pasada correcta sin ningun PATCH y con resumen en cero', () => {
  const responder = responderPorPosicion([]);
  const resultado = pasada([], responder);
  assert.equal(resultado.estado, 'correcta');
  assert.deepEqual(resultado.resumen, { recibidos: 0, omitidos: 0, patch_intentados: 0, actualizados: 0 });
  assert.deepEqual(resultado.peticiones, []);
  assert.deepEqual(resultado.registros, []);
  assert.deepEqual(responder.llamadas, []);
});

test('si todos los Shipments se omiten, la pasada es correcta, sin PATCH, y recibidos es igual a omitidos', () => {
  const lista = [envio(1, { assigned_at: null }), envio(2, { priority: 'x' }), envio(3, { estimated_delivery: null })];
  const responder = responderPorPosicion([]);
  const resultado = pasada(lista, responder);
  assert.equal(resultado.estado, 'correcta');
  assert.deepEqual(resultado.resumen, { recibidos: 3, omitidos: 3, patch_intentados: 0, actualizados: 0 });
  assert.deepEqual(responder.llamadas, []);
  assert.equal(resultado.registros.length, 3);
});

test('los 400 y 404 se registran y la pasada continua con el resto de la lista', () => {
  for (const [codigo, categoria] of [[400, 'estado_cambiado'], [404, 'shipment_inexistente']]) {
    const responder = responderPorPosicion([undefined, respuesta(codigo, null)]);
    const resultado = pasada(LISTA_DE_CINCO, responder);
    assert.equal(resultado.estado, 'correcta');
    assert.equal(responder.llamadas.length, 5, 'se intentaron todos los PATCH');
    assert.equal(resultado.resultados[1].registro.categoria, categoria);
    assert.deepEqual(resultado.resumen, { recibidos: 5, omitidos: 0, patch_intentados: 5, actualizados: 4 });
  }
});

// ---------------------------------------------------------------------------
// Detencion: ningun PATCH adicional
// ---------------------------------------------------------------------------

const RESPUESTAS_QUE_DETIENEN = [
  ['422', respuesta(422, { detail: [] })],
  ['401', respuesta(401, null)],
  ['403', respuesta(403, null)],
  ['503', respuesta(503, null)],
  ['500', respuesta(500, null)],
  ['502', respuesta(502, null)],
  ['599', respuesta(599, null)],
  ['409 (otro codigo)', respuesta(409, null)],
  ['302 (otro codigo)', respuesta(302, null)],
  ['timeout', fallo('timeout')],
  ['error de comunicacion', fallo('comunicacion')],
  ['200 con cuerpo que no es objeto', respuesta(200, 'ok')],
  ['200 con id de otro Shipment', (p) => respuesta(200, { id: uuid(999), delay_risk_score: p.cuerpo.delay_risk_score })],
  ['200 con score distinto del enviado', (p) => respuesta(200, { id: p.shipment_id, delay_risk_score: 0.01 })],
  ['200 sin delay_risk_score', (p) => respuesta(200, { id: p.shipment_id })]
];

for (const [descripcion, dada] of RESPUESTAS_QUE_DETIENEN) {
  for (const posicion of [0, 2, 4]) {
    test('PATCH ' + (posicion + 1) + ' de 5 con ' + descripcion + ': se detiene y no se envia ningun PATCH posterior', () => {
      const respuestas = [];
      respuestas[posicion] = dada;
      const responder = responderPorPosicion(respuestas);
      const resultado = pasada(LISTA_DE_CINCO, responder);
      assert.equal(resultado.estado, 'fallida');
      assert.equal(responder.llamadas.length, posicion + 1, 'ningun PATCH despues del que detuvo');
      assert.equal(resultado.peticiones.length, posicion + 1);
      assert.equal(resultado.resultados[posicion].accion, 'detener');
      assert.equal(resultado.resumen, null, 'una pasada detenida no tiene resumen');
      // Los Shipments posteriores nunca se enviaron.
      for (const posterior of LISTA_DE_CINCO.slice(posicion + 1)) {
        assert.ok(!responder.llamadas.includes(posterior.id), 'se envio ' + posterior.id);
      }
    });
  }
}

test('una detencion no se reintenta: cada Shipment se envia como maximo una vez', () => {
  for (const dada of [fallo('timeout'), fallo('comunicacion'), respuesta(500, null), respuesta(422, null)]) {
    const responder = responderPorPosicion([undefined, dada]);
    const resultado = pasada(LISTA_DE_CINCO, responder);
    assert.equal(new Set(responder.llamadas).size, responder.llamadas.length);
    assert.equal(responder.llamadas.length, 2);
    assert.equal(resultado.estado, 'fallida');
  }
});

// ---------------------------------------------------------------------------
// Detencion en la consulta o en la validacion: ningun PATCH
// ---------------------------------------------------------------------------

test('una consulta fallida o una lista que incumple el contrato se detiene sin ningun PATCH ni resumen', () => {
  const sinPriority = envio(9);
  delete sinPriority.priority;
  const consultas = [
    fallo('timeout'), fallo('comunicacion'), respuesta(500, null), respuesta(401, null), respuesta(404, null),
    respuesta(200, null), respuesta(200, { items: [] }), respuesta(200, 'texto'),
    respuesta(200, [envio(1), null]), respuesta(200, [envio(1), envio(2, { id: 'no' })]),
    respuesta(200, [envio(1), envio(1)]), respuesta(200, [envio(1), sinPriority])
  ];
  for (const consulta of consultas) {
    const responder = responderPorPosicion([]);
    const resultado = pasada([], responder, { consulta });
    assert.equal(resultado.estado, 'fallida', JSON.stringify(consulta));
    assert.deepEqual(responder.llamadas, [], JSON.stringify(consulta));
    assert.equal(resultado.resumen, null);
    assert.equal(resultado.registros.length, 1);
    assert.equal(resultado.registros[0].accion, 'detener');
    assert.deepEqual(resultado.validacion.para_calcular, []);
  }
});

// ---------------------------------------------------------------------------
// Extremo a extremo con reloj controlado
// ---------------------------------------------------------------------------

test('con Date.now() controlado, referencia() alimenta la pasada y fija las 15:00:00Z de las pruebas', () => {
  const { referencia } = cargados.referencia.funciones;
  const { referencia_us: referenciaUs } = JSON.parse(JSON.stringify(referencia()));
  assert.equal(referenciaUs, REFERENCIA_US);
  const resultado = simularPasada(funciones, {
    referencia_us: referenciaUs,
    consulta: respuesta(200, [envio(1, { assigned_at: '2026-01-15T14:59:59.999999Z' }), envio(2, { assigned_at: '2026-01-15T15:00:00.000001Z' })]),
    responderPatch: okDe
  });
  assert.equal(resultado.estado, 'correcta');
  assert.deepEqual(resultado.resumen, { recibidos: 2, omitidos: 1, patch_intentados: 1, actualizados: 1 });
  assert.equal(resultado.registros[0].motivo, 'assigned_at_posterior_a_la_referencia');
  assert.equal(leerDelContexto(cargados.referencia.contexto, 'globalThis.__llamadasANow'), 1);
});

test('el instante de referencia se captura una vez por pasada y no cambia aunque el reloj avance', () => {
  // El reloj avanza una hora y dos horas entre lecturas; la pasada solo lee la primera.
  const t0 = 1768489200000;
  const reloj = cargarFragmento('referencia', { reloj: [t0, t0 + 3600000, t0 + 7200000] });
  const { referencia_us: referenciaUs } = JSON.parse(JSON.stringify(reloj.funciones.referencia()));
  assert.equal(referenciaUs, String(t0) + '000');
  const lista = [envio(1), envio(2), envio(3)];
  const responder = responderPorPosicion([]);
  const resultado = simularPasada(funciones, { referencia_us: referenciaUs, consulta: respuesta(200, lista), responderPatch: responder });
  assert.equal(resultado.estado, 'correcta');
  assert.deepEqual(resultado.validacion.para_calcular.map((s) => s.referencia_us), [referenciaUs, referenciaUs, referenciaUs]);
  // Mismos datos y misma referencia: el score del primero y del ultimo PATCH es identico.
  assert.deepEqual(resultado.peticiones.map((p) => p.cuerpo.delay_risk_score), [0.6, 0.6, 0.6]);
  assert.equal(leerDelContexto(reloj.contexto, 'globalThis.__llamadasANow'), 1, 'el reloj se leyo una sola vez');
});

test('la lista completa se valida antes del primer PATCH: un error de contrato al final impide todos los PATCH', () => {
  const prefijoValido = Array.from({ length: 6 }, (_, i) => envio(i + 1));
  const responder = responderPorPosicion([]);
  const resultado = pasada(prefijoValido.concat([envio(7, { id: 'no-es-uuid' })]), responder);
  assert.equal(resultado.estado, 'fallida');
  assert.deepEqual(responder.llamadas, []);
  assert.equal(resultado.validacion.recibidos, 7);
});

test('el caso frontera de 3.5 h llega como 0.7 al PATCH y no es mayor que 0.7', () => {
  const lista = [envio(1, { assigned_at: '2026-01-15T11:30:00Z', estimated_delivery: '2026-01-15T15:30:00Z' })];
  const resultado = pasada(lista, responderPorPosicion([]));
  assert.equal(resultado.peticiones[0].cuerpo.delay_risk_score, 0.7);
  assert.equal(resultado.peticiones[0].cuerpo.delay_risk_score > 0.7, false);
});

// ---------------------------------------------------------------------------
// Pasadas aleatorias: invariantes y contraste con el oraculo
// ---------------------------------------------------------------------------

test('500 pasadas aleatorias cumplen las invariantes y se detienen donde indica el oraculo', () => {
  const prng = crearPrng(31122026);
  const codigos = [200, 200, 200, 200, 200, 200, 400, 404, 422, 500, 503, 401, 409];
  let correctas = 0;
  let fallidas = 0;
  for (let i = 0; i < 500; i++) {
    const longitud = prng.entero(0, 9);
    const lista = [];
    for (let n = 1; n <= longitud; n++) {
      const cambios = {
        assigned_at: prng.elegir(['2026-01-15T12:00:00Z', '2026-01-15T14:00:00Z', '2026-01-15T11:30:00Z']),
        priority: prng.elegir(['normal', 'high', 'critical'])
      };
      const r = prng.entero(0, 9);
      if (r === 0) cambios.priority = prng.elegir(['urgent', null, 'Critical']);
      else if (r === 1) cambios.assigned_at = prng.elegir([null, 'x', '2027-01-01T00:00:00Z']);
      lista.push(envio(n, cambios));
    }
    const respuestasPorPosicion = Array.from({ length: 12 }, () => {
      const codigo = prng.elegir(codigos);
      if (prng.entero(0, 25) === 0) return fallo(prng.elegir(['timeout', 'comunicacion']));
      return codigo === 200 ? undefined : respuesta(codigo, null);
    });
    const responder = responderPorPosicion(respuestasPorPosicion);
    const resultado = pasada(lista, responder);

    // Detencion esperada segun el oraculo de clasificacion.
    const validos = resultado.validacion.para_calcular;
    let indiceDeParada = -1;
    for (let k = 0; k < validos.length; k++) {
      const dada = respuestasPorPosicion[k];
      const llamada = dada === undefined
        ? respuesta(200, { id: validos[k].shipment_id, delay_risk_score: resultado.peticiones[k] ? resultado.peticiones[k].cuerpo.delay_risk_score : 0 })
        : dada;
      const veredicto = clasificacionEsperada({
        shipment_id: validos[k].shipment_id,
        delay_risk_score_enviado: resultado.peticiones[k] ? resultado.peticiones[k].cuerpo.delay_risk_score : 0,
        llamada
      });
      if (veredicto.accion === 'detener') { indiceDeParada = k; break; }
    }
    if (indiceDeParada === -1) {
      correctas += 1;
      assert.equal(resultado.estado, 'correcta');
      assert.equal(resultado.peticiones.length, validos.length);
      afirmarResumen(resultado.resumen);
      assert.equal(resultado.resumen.recibidos, resultado.resumen.omitidos + resultado.resumen.patch_intentados);
      assert.equal(resultado.resumen.patch_intentados, validos.length);
      assert.ok(resultado.resumen.actualizados <= resultado.resumen.patch_intentados);
    } else {
      fallidas += 1;
      assert.equal(resultado.estado, 'fallida');
      assert.equal(resultado.peticiones.length, indiceDeParada + 1, 'ningun PATCH despues de detener');
      assert.equal(resultado.resumen, null);
    }
  }
  assert.ok(correctas > 50 && fallidas > 50, correctas + ' / ' + fallidas);
});

test('las pasadas no usan Date en la logica pura', () => {
  for (const nombre of ['validacion', 'calculo', 'clasificacion']) {
    assert.deepEqual(leerDelContexto(cargados[nombre].contexto, 'globalThis.__usosDeDate'), [], nombre);
  }
});
