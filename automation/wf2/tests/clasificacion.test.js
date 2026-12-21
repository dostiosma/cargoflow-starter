'use strict';

// Fragmento `clasificacion`: `clasificar` y `resumir` (spec, seccion 9:
// «Categorias y acciones», «Contrato de la respuesta 200 del PATCH»,
// «Errores de FastAPI en WF2» y «Resumen de la pasada»; seccion 14:
// «Categorias y acciones», «Respuestas 200 invalidas», «Resumen»).

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, leerDelContexto, llamar, respuesta, fallo, uuid, crearPrng } = require('./harness');
const { clasificacionEsperada, normalizarMotivosLibres, MOTIVO_LIBRE } = require('./oraculo');
const {
  afirmarSalidaDeClasificar,
  afirmarResumen,
  CATEGORIAS,
  CATEGORIA_RESERVADA
} = require('./contratos');

const { funciones, contexto } = cargarFragmento('clasificacion');

const ID = uuid(7);
const clasificar = (entrada) => {
  const salida = llamar(funciones.clasificar, entrada);
  afirmarSalidaDeClasificar(salida);
  return salida;
};
const patch = (llamada, enviado, id) => clasificar({
  shipment_id: id === undefined ? ID : id,
  delay_risk_score_enviado: enviado === undefined ? 0.6 : enviado,
  llamada
});
const sinMotivos = (salida) => normalizarMotivosLibres(salida);

function esperado(accion, actualizado, categoria, codigoHttp, id) {
  const registro = { etapa: 'actualizacion', shipment_id: id === undefined ? ID : id, categoria };
  if (codigoHttp !== undefined) registro.codigo_http = codigoHttp;
  registro.motivo = MOTIVO_LIBRE;
  registro.accion = accion;
  return { accion, actualizado, registro };
}

const OK = (extra) => respuesta(200, Object.assign({ id: ID, delay_risk_score: 0.6 }, extra || {}));

// ---------------------------------------------------------------------------
// Categorias y acciones del PATCH (tabla literal)
// ---------------------------------------------------------------------------

test('200 valido: riesgo_actualizado, continuar y actualizado verdadero', () => {
  assert.deepEqual(sinMotivos(patch(OK())), esperado('continuar', true, 'riesgo_actualizado', 200));
});

test('400: estado_cambiado y continuar', () => {
  for (const cuerpo of [{ detail: 'Shipment is not in_transit' }, null, 'texto', [], 5]) {
    assert.deepEqual(sinMotivos(patch(respuesta(400, cuerpo))), esperado('continuar', false, 'estado_cambiado', 400));
  }
});

test('404: shipment_inexistente y continuar', () => {
  for (const cuerpo of [{ detail: 'Shipment not found' }, null, 'texto', [], 5]) {
    assert.deepEqual(sinMotivos(patch(respuesta(404, cuerpo))), esperado('continuar', false, 'shipment_inexistente', 404));
  }
});

test('422: error_de_contrato y detener', () => {
  for (const cuerpo of [{ detail: [{ loc: ['body'], msg: 'x' }] }, null, 'texto']) {
    assert.deepEqual(sinMotivos(patch(respuesta(422, cuerpo))), esperado('detener', false, 'error_de_contrato', 422));
  }
});

test('401, 403 y 503: resultado_inesperado y detener (ninguno es configuracion_o_autorizacion)', () => {
  for (const codigo of [401, 403, 503]) {
    const salida = patch(respuesta(codigo, { detail: 'x' }));
    assert.deepEqual(sinMotivos(salida), esperado('detener', false, 'resultado_inesperado', codigo), String(codigo));
    assert.notEqual(salida.registro.categoria, CATEGORIA_RESERVADA);
  }
});

test('5xx distinto de 503: resultado_incierto y detener', () => {
  for (const codigo of [500, 501, 502, 504, 505, 507, 511, 550, 599]) {
    assert.deepEqual(sinMotivos(patch(respuesta(codigo, null))), esperado('detener', false, 'resultado_incierto', codigo), String(codigo));
  }
});

test('cualquier otro codigo: resultado_inesperado y detener', () => {
  for (const codigo of [100, 101, 199, 201, 202, 204, 206, 300, 301, 302, 304, 307, 399, 402, 405, 408, 409, 410, 418, 429, 499, 600, 999, 0, -1, 1000]) {
    assert.deepEqual(sinMotivos(patch(respuesta(codigo, null))), esperado('detener', false, 'resultado_inesperado', codigo), String(codigo));
  }
});

for (const tipoDeFallo of ['timeout', 'comunicacion']) {
  test('PATCH con ' + tipoDeFallo + ': resultado_incierto y detener, sin codigo_http', () => {
    const salida = patch(fallo(tipoDeFallo));
    assert.deepEqual(sinMotivos(salida), esperado('detener', false, 'resultado_incierto'));
    assert.ok(!('codigo_http' in salida.registro));
  });
}

test('el barrido de los codigos -5 a 999 coincide con el oraculo y nunca emite la categoria reservada', () => {
  for (let codigo = -5; codigo <= 999; codigo++) {
    const entrada = { shipment_id: ID, delay_risk_score_enviado: 0.6, llamada: respuesta(codigo, codigo === 200 ? { id: ID, delay_risk_score: 0.6 } : null) };
    const real = sinMotivos(clasificar(entrada));
    assert.deepEqual(real, clasificacionEsperada(entrada), 'codigo ' + codigo);
    assert.ok(CATEGORIAS.includes(real.registro.categoria));
    assert.notEqual(real.registro.categoria, CATEGORIA_RESERVADA);
  }
});

test('actualizado es verdadero solo con riesgo_actualizado, que es la unica categoria de actualizacion confirmada', () => {
  const casos = [OK(), respuesta(200, null), respuesta(400, null), respuesta(404, null), respuesta(422, null),
    respuesta(500, null), respuesta(401, null), fallo('timeout'), fallo('comunicacion')];
  const verdaderos = casos.map((c) => patch(c)).filter((s) => s.actualizado);
  assert.equal(verdaderos.length, 1);
  assert.equal(verdaderos[0].registro.categoria, 'riesgo_actualizado');
});

// ---------------------------------------------------------------------------
// Contrato de la respuesta 200
// ---------------------------------------------------------------------------

test('200 valido: el id puede diferir en capitalizacion y el cuerpo puede traer mas propiedades', () => {
  const idMixto = 'AbCdEf01-2345-4789-8aBc-0123456789Ab';
  for (const id of [idMixto, idMixto.toLowerCase(), idMixto.toUpperCase()]) {
    const salida = patch(respuesta(200, { id, delay_risk_score: 0.6, status: 'in_transit', priority: 'normal' }), 0.6, idMixto);
    assert.equal(salida.registro.categoria, 'riesgo_actualizado', id);
    assert.equal(salida.registro.shipment_id, idMixto, 'el registro lleva el id solicitado');
  }
});

test('200 valido: tolerancia absoluta de 1e-9 y limites 0 y 1', () => {
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 0.8 + 5e-10 }), 0.8).registro.categoria, 'riesgo_actualizado');
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 0.8 - 5e-10 }), 0.8).registro.categoria, 'riesgo_actualizado');
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 0 }), 0).registro.categoria, 'riesgo_actualizado');
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 1 }), 1).registro.categoria, 'riesgo_actualizado');
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 0.7 }), 0.7).registro.categoria, 'riesgo_actualizado');
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 1 - 5e-10 }), 1).registro.categoria, 'riesgo_actualizado');
  assert.equal(patch(respuesta(200, { id: ID, delay_risk_score: 5e-10 }), 0).registro.categoria, 'riesgo_actualizado');
});

const RESPUESTAS_200_INVALIDAS = [
  ['cuerpo null', null],
  ['cuerpo lista', [{ id: ID, delay_risk_score: 0.6 }]],
  ['cuerpo texto', JSON.stringify({ id: ID, delay_risk_score: 0.6 })],
  ['cuerpo texto vacio', ''],
  ['cuerpo numero', 0.6],
  ['cuerpo booleano', true],
  ['cuerpo objeto vacio', {}],
  ['sin id', { delay_risk_score: 0.6 }],
  ['id de otro Shipment', { id: uuid(8), delay_risk_score: 0.6 }],
  ['id que difiere en un caracter', { id: ID.slice(0, -1) + 'f', delay_risk_score: 0.6 }],
  ['id con espacio al final', { id: ID + ' ', delay_risk_score: 0.6 }],
  ['id nulo', { id: null, delay_risk_score: 0.6 }],
  ['id numerico', { id: 7, delay_risk_score: 0.6 }],
  ['id en una lista', { id: [ID], delay_risk_score: 0.6 }],
  ['sin delay_risk_score', { id: ID }],
  ['delay_risk_score nulo', { id: ID, delay_risk_score: null }],
  ['delay_risk_score como texto', { id: ID, delay_risk_score: '0.6' }],
  ['delay_risk_score como texto con 15 decimales', { id: ID, delay_risk_score: '0.600000000000000' }],
  ['delay_risk_score booleano verdadero', { id: ID, delay_risk_score: true }],
  ['delay_risk_score booleano falso', { id: ID, delay_risk_score: false }],
  ['delay_risk_score objeto', { id: ID, delay_risk_score: { valor: 0.6 } }],
  ['delay_risk_score lista', { id: ID, delay_risk_score: [0.6] }],
  ['delay_risk_score NaN', { id: ID, delay_risk_score: NaN }],
  ['delay_risk_score Infinity', { id: ID, delay_risk_score: Infinity }],
  ['delay_risk_score -Infinity', { id: ID, delay_risk_score: -Infinity }],
  ['delay_risk_score negativo', { id: ID, delay_risk_score: -0.1 }],
  ['delay_risk_score ligeramente negativo', { id: ID, delay_risk_score: -1e-12 }],
  ['delay_risk_score mayor que 1', { id: ID, delay_risk_score: 1.0000001 }],
  ['delay_risk_score muy mayor que 1', { id: ID, delay_risk_score: 7 }],
  ['delay_risk_score distinto del enviado en 2e-9', { id: ID, delay_risk_score: 0.6 + 2e-9 }],
  ['delay_risk_score distinto del enviado en 1e-6', { id: ID, delay_risk_score: 0.600001 }],
  ['delay_risk_score muy distinto del enviado', { id: ID, delay_risk_score: 0.1 }]
];

for (const [descripcion, cuerpo] of RESPUESTAS_200_INVALIDAS) {
  test('200 invalido (' + descripcion + '): error_de_contrato y detener, no una actualizacion confirmada', () => {
    const salida = patch(respuesta(200, cuerpo), 0.6);
    assert.deepEqual(sinMotivos(salida), esperado('detener', false, 'error_de_contrato', 200));
    assert.equal(salida.actualizado, false);
  });
}

test('200 invalido: los valores de la seccion 14 (1.1; habiendo enviado 1, 1.0000000005; -0.1)', () => {
  const en = (score, enviado) => patch(respuesta(200, { id: ID, delay_risk_score: score }), enviado).registro;
  assert.equal(en(1.1, 1).categoria, 'error_de_contrato');
  assert.equal(en(1.0000000005, 1).categoria, 'error_de_contrato', 'mayor que 1 aunque difiera menos de 1e-9 del enviado');
  assert.equal(en(-0.1, 0).categoria, 'error_de_contrato');
  assert.equal(en(-0.0000000005, 0).categoria, 'error_de_contrato', 'menor que 0 aunque difiera menos de 1e-9');
});

test('200 valido: una diferencia de exactamente 1e-9 con el enviado se acepta y una de 2e-9 no', () => {
  const en = (score, enviado) => patch(respuesta(200, { id: ID, delay_risk_score: score }), enviado).registro.categoria;
  assert.equal(en(1e-9, 0), 'riesgo_actualizado');
  assert.equal(en(2e-9, 0), 'error_de_contrato');
  assert.equal(en(0.9999999995, 1), 'riesgo_actualizado');
  assert.equal(en(0.9999999979, 1), 'error_de_contrato');
});

test('200 con un delay_risk_score presente como propiedad heredada o ausente no cuenta', () => {
  const cuerpo = Object.create({ delay_risk_score: 0.6 });
  cuerpo.id = ID;
  // Un objeto con prototipo no plano o propiedad heredada no es JSON recibido de una respuesta.
  const salida = patch(respuesta(200, cuerpo), 0.6);
  assert.equal(salida.registro.categoria, 'error_de_contrato');
});

test('200 con delay_risk_score en un score enviado no numerico no se confirma', () => {
  for (const enviado of ['0.6', null, undefined, NaN, {}, [0.6]]) {
    const entrada = { shipment_id: ID, llamada: respuesta(200, { id: ID, delay_risk_score: 0.6 }) };
    if (enviado !== undefined) {
      entrada.delay_risk_score_enviado = enviado;
    }
    assert.equal(clasificar(entrada).registro.categoria, 'error_de_contrato', String(enviado));
  }
});

// ---------------------------------------------------------------------------
// Estructura del registro y limites de lo que se registra
// ---------------------------------------------------------------------------

test('el registro del PATCH tiene exactamente etapa, shipment_id, categoria, [codigo_http,] motivo y accion', () => {
  const conRespuesta = patch(respuesta(404, null)).registro;
  assert.deepEqual(Object.keys(conRespuesta).sort(), ['accion', 'categoria', 'codigo_http', 'etapa', 'motivo', 'shipment_id']);
  const conFallo = patch(fallo('timeout')).registro;
  assert.deepEqual(Object.keys(conFallo).sort(), ['accion', 'categoria', 'etapa', 'motivo', 'shipment_id']);
  assert.equal(conRespuesta.etapa, 'actualizacion');
  assert.equal(conRespuesta.shipment_id, ID);
  assert.equal(conRespuesta.accion, patch(respuesta(404, null)).accion);
});

test('shipment_id del registro es el solicitado, con su capitalizacion original', () => {
  const id = uuid(300).toUpperCase();
  assert.equal(patch(respuesta(404, null), 0.1, id).registro.shipment_id, id);
  assert.equal(patch(fallo('timeout'), 0.1, id).registro.shipment_id, id);
});

test('ningun registro contiene secretos, cabeceras ni contenido de los cuerpos recibidos', () => {
  const secreto = 'clave-super-secreta-123';
  const cuerpos = [
    { detail: secreto },
    secreto,
    { id: ID, delay_risk_score: 'no-numero-' + secreto },
    [secreto]
  ];
  for (const codigo of [200, 400, 404, 422, 500, 503, 401, 302]) {
    for (const cuerpo of cuerpos) {
      const llamada = Object.assign(respuesta(codigo, cuerpo), {
        cabeceras: { 'X-N8N-API-Key': secreto, Authorization: 'Bearer ' + secreto },
        url: 'http://servicio/token=' + secreto
      });
      assert.ok(!JSON.stringify(patch(llamada)).includes(secreto), 'codigo ' + codigo);
    }
  }
  const conCabeceras = Object.assign(fallo('comunicacion'), { error: secreto, cabeceras: { Authorization: secreto } });
  assert.ok(!JSON.stringify(patch(conCabeceras)).includes(secreto));
  assert.ok(!JSON.stringify(patch(OK({ extra: secreto }))).includes(secreto));
});

test('los cuerpos que no son JSON o tienen otra forma no hacen lanzar la funcion en ningun codigo', () => {
  const cuerpos = [null, undefined, '', 'Internal Server Error', '<html>', 0, 1, true, false, [], [null], [[]], {}, { a: { b: 1 } }];
  for (const codigo of [200, 400, 404, 422, 500, 503, 401, 403, 204, 302, 0]) {
    for (const cuerpo of cuerpos) {
      const llamada = { tipo: 'respuesta', codigo_http: codigo };
      if (cuerpo !== undefined) llamada.cuerpo = cuerpo;
      afirmarSalidaDeClasificar(llamar(funciones.clasificar, { shipment_id: ID, delay_risk_score_enviado: 0.6, llamada }));
    }
  }
});

// ---------------------------------------------------------------------------
// Entradas fuera del contrato (la funcion es total y se detiene)
// ---------------------------------------------------------------------------

test('fuera del contrato: llamadas malformadas no lanzan y detienen como resultado_inesperado', () => {
  const llamadas = [
    undefined, null, [], 'respuesta', 5, {}, { tipo: 'otra' },
    { tipo: 'fallo' }, { tipo: 'fallo', fallo: 'otro' }, { tipo: 'fallo', fallo: ['timeout'] },
    { tipo: 'respuesta' }, { tipo: 'respuesta', codigo_http: '200' }, { tipo: 'respuesta', codigo_http: 200.5 },
    { tipo: 'respuesta', codigo_http: null }, { tipo: 'respuesta', codigo_http: [200] }, { tipo: 'respuesta', codigo_http: NaN }
  ];
  for (const llamada of llamadas) {
    const entrada = { shipment_id: ID, delay_risk_score_enviado: 0.6 };
    if (llamada !== undefined) entrada.llamada = llamada;
    const salida = llamar(funciones.clasificar, entrada);
    afirmarSalidaDeClasificar(salida);
    assert.equal(salida.accion, 'detener', JSON.stringify(llamada));
    assert.equal(salida.registro.categoria, 'resultado_inesperado', JSON.stringify(llamada));
  }
  for (const entrada of [undefined, null, [], 'x', 5, {}]) {
    const salida = llamar(funciones.clasificar, entrada);
    afirmarSalidaDeClasificar(salida);
    assert.equal(salida.accion, 'detener');
  }
});

test('2000 entradas aleatorias dentro del contrato coinciden con el oraculo independiente', () => {
  const prng = crearPrng(777);
  const codigos = [200, 200, 200, 400, 404, 422, 401, 403, 503, 500, 502, 504, 599, 301, 409, 429, 201, 204, 100, 600, 0];
  const scores = [0, 0.2, 0.4, 0.6, 0.7, 0.8, 1, 0.123456789012345];
  const vistos = {};
  for (let i = 0; i < 2000; i++) {
    const enviado = prng.elegir(scores);
    const mod = prng.entero(0, 12);
    let llamada;
    if (prng.entero(0, 15) === 0) {
      llamada = fallo(prng.elegir(['timeout', 'comunicacion']));
    } else {
      const codigo = prng.elegir(codigos);
      let cuerpo = null;
      if (codigo === 200) {
        const delta = prng.elegir([0, 0, 0, 5e-10, -5e-10, 2e-9, -2e-9, 0.1]);
        cuerpo = prng.elegir([
          { id: ID, delay_risk_score: enviado + delta },
          { id: ID.toUpperCase(), delay_risk_score: enviado },
          { id: uuid(9), delay_risk_score: enviado },
          { delay_risk_score: enviado },
          { id: ID },
          { id: ID, delay_risk_score: String(enviado) },
          { id: ID, delay_risk_score: null },
          { id: ID, delay_risk_score: -0.5 },
          { id: ID, delay_risk_score: 1.5 },
          null, [], 'texto'
        ]);
      } else if (mod < 4) {
        cuerpo = { detail: 'x' };
      }
      llamada = respuesta(codigo, cuerpo);
    }
    const entrada = { shipment_id: ID, delay_risk_score_enviado: enviado, llamada };
    const real = sinMotivos(clasificar(entrada));
    assert.deepEqual(real, clasificacionEsperada(entrada), JSON.stringify(entrada));
    vistos[real.registro.categoria] = (vistos[real.registro.categoria] || 0) + 1;
  }
  for (const categoria of ['riesgo_actualizado', 'estado_cambiado', 'shipment_inexistente', 'error_de_contrato',
    'resultado_incierto', 'resultado_inesperado']) {
    assert.ok(vistos[categoria] > 20, categoria + ': ' + vistos[categoria]);
  }
  assert.ok(!(CATEGORIA_RESERVADA in vistos));
});

// ---------------------------------------------------------------------------
// resumir
// ---------------------------------------------------------------------------

function resultadoDe(llamada, id) {
  return patch(llamada, 0.6, id);
}

test('resumir cuenta los PATCH intentados y los actualizados, y copia recibidos y omitidos', () => {
  const resultados = [
    resultadoDe(OK(), ID),
    resultadoDe(respuesta(400, null), uuid(2)),
    resultadoDe(respuesta(200, { id: uuid(3), delay_risk_score: 0.6 }), uuid(3)),
    resultadoDe(respuesta(404, null), uuid(4)),
    resultadoDe(respuesta(200, { id: uuid(5), delay_risk_score: 0.6 }), uuid(5))
  ];
  const resumen = llamar(funciones.resumir, { recibidos: 7, omitidos: 2, resultados });
  afirmarResumen(resumen);
  assert.deepEqual(resumen, { recibidos: 7, omitidos: 2, patch_intentados: 5, actualizados: 3 });
  assert.equal(resumen.recibidos, resumen.omitidos + resumen.patch_intentados);
  assert.ok(resumen.actualizados <= resumen.patch_intentados);
});

test('resumir: los 400 y 404 son intentados pero no actualizados', () => {
  const resultados = [resultadoDe(respuesta(400, null)), resultadoDe(respuesta(404, null))];
  assert.deepEqual(llamar(funciones.resumir, { recibidos: 2, omitidos: 0, resultados }),
    { recibidos: 2, omitidos: 0, patch_intentados: 2, actualizados: 0 });
});

test('resumir: sin PATCH (lista vacia o todos omitidos) da cero intentados y cero actualizados', () => {
  assert.deepEqual(llamar(funciones.resumir, { recibidos: 0, omitidos: 0, resultados: [] }),
    { recibidos: 0, omitidos: 0, patch_intentados: 0, actualizados: 0 });
  assert.deepEqual(llamar(funciones.resumir, { recibidos: 4, omitidos: 4, resultados: [] }),
    { recibidos: 4, omitidos: 4, patch_intentados: 0, actualizados: 0 });
});

test('resumir: todos actualizados', () => {
  const resultados = [1, 2, 3].map((n) => resultadoDe(respuesta(200, { id: uuid(n), delay_risk_score: 0.6 }), uuid(n)));
  assert.deepEqual(llamar(funciones.resumir, { recibidos: 3, omitidos: 0, resultados }),
    { recibidos: 3, omitidos: 0, patch_intentados: 3, actualizados: 3 });
});

test('el resumen es un objeto separado de los registros: no tiene propiedades de registro', () => {
  const resumen = llamar(funciones.resumir, { recibidos: 1, omitidos: 0, resultados: [resultadoDe(OK())] });
  for (const clave of ['etapa', 'shipment_id', 'categoria', 'codigo_http', 'motivo', 'accion']) {
    assert.ok(!(clave in resumen), clave);
  }
});

test('resumir no modifica los resultados recibidos', () => {
  const resultados = [resultadoDe(OK()), resultadoDe(respuesta(404, null))];
  const antes = JSON.stringify(resultados);
  llamar(funciones.resumir, { recibidos: 2, omitidos: 0, resultados });
  assert.equal(JSON.stringify(resultados), antes);
});

test('resumir rechaza una pasada detenida: no se presenta como una pasada con resumen (proteccion fuera del contrato)', () => {
  const detenida = [resultadoDe(OK()), resultadoDe(respuesta(422, null))];
  assert.equal(detenida[1].accion, 'detener');
  assert.throws(() => funciones.resumir({ recibidos: 2, omitidos: 0, resultados: detenida }), /sin detenerse/);
  assert.throws(() => funciones.resumir({ recibidos: 1, omitidos: 0, resultados: [{ actualizado: true }] }), /sin detenerse/);
});

test('la clasificacion y el resumen no usan Date', () => {
  assert.deepEqual(leerDelContexto(contexto, 'globalThis.__usosDeDate'), []);
});
