'use strict';

// `validar`: comprobaciones de contrato de la consulta (spec, seccion 9:
// «Fragmento `validacion`», «Orden de las comprobaciones de contrato»,
// tablas de «Consulta (`GET`)» y «Errores de FastAPI en WF2»; seccion 14:
// «Lista y UUID», «Contrato de datos» y «Contadores del resumen»).

const test = require('node:test');
const assert = require('node:assert/strict');

const {
  cargarFragmento,
  leerDelContexto,
  llamar,
  envio,
  respuesta,
  fallo,
  uuid,
  crearPrng,
  REFERENCIA_US
} = require('./harness');
const { validacionEsperada, normalizarMotivosLibres, MOTIVO_LIBRE } = require('./oraculo');
const { afirmarSalidaDeValidar, CATEGORIAS, CATEGORIA_RESERVADA } = require('./contratos');

const { funciones, contexto } = cargarFragmento('validacion');
const entradaDe = (consulta, referencia) => ({
  referencia_us: referencia === undefined ? REFERENCIA_US : referencia,
  consulta
});
const validar = (entrada) => {
  const salida = llamar(funciones.validar, entrada);
  afirmarSalidaDeValidar(salida);
  return salida;
};
const validarConsulta = (consulta) => validar(entradaDe(consulta));
const sinMotivos = (salida) => normalizarMotivosLibres(salida);

function parada(recibidos, registro) {
  return {
    accion: 'detener',
    recibidos,
    omitidos: 0,
    para_calcular: [],
    registros: [Object.assign({ motivo: MOTIVO_LIBRE, accion: 'detener' }, registro)]
  };
}

// ---------------------------------------------------------------------------
// (1) Resultado de la consulta: tabla de categorias
// ---------------------------------------------------------------------------

const CODIGOS_DISTINTOS_DE_200 = [
  99, 100, 101, 199, 201, 202, 204, 206, 299, 300, 301, 302, 303, 304, 307, 308, 399,
  400, 401, 403, 404, 405, 408, 409, 418, 422, 429, 499, 500, 501, 502, 503, 504, 505, 511, 599,
  600, 700, 999, 1000, 0, -1, -200
];

for (const codigo of CODIGOS_DISTINTOS_DE_200) {
  test('consulta con codigo ' + codigo + ': resultado_inesperado y detener, con el codigo registrado', () => {
    const lista = [envio(1)];
    for (const cuerpo of [lista, null, 'error', { detail: 'x' }, []]) {
      assert.deepEqual(sinMotivos(validarConsulta(respuesta(codigo, cuerpo))), parada(0, {
        etapa: 'consulta',
        categoria: 'resultado_inesperado',
        codigo_http: codigo
      }), 'cuerpo ' + JSON.stringify(cuerpo));
    }
  });
}

test('la consulta con 401, 403, 503 y 5xx no se atribuye a configuracion, autorizacion ni incertidumbre', () => {
  for (const codigo of [401, 403, 503, 500, 502, 504, 599]) {
    const registro = validarConsulta(respuesta(codigo, null)).registros[0];
    assert.equal(registro.categoria, 'resultado_inesperado', String(codigo));
    assert.notEqual(registro.categoria, CATEGORIA_RESERVADA);
    assert.equal(registro.codigo_http, codigo);
  }
});

for (const tipoDeFallo of ['timeout', 'comunicacion']) {
  test('consulta con ' + tipoDeFallo + ': resultado_incierto y detener, sin codigo_http', () => {
    const salida = validarConsulta(fallo(tipoDeFallo));
    assert.deepEqual(sinMotivos(salida), parada(0, { etapa: 'consulta', categoria: 'resultado_incierto' }));
    assert.ok(!Object.prototype.hasOwnProperty.call(salida.registros[0], 'codigo_http'));
    assert.ok(!Object.prototype.hasOwnProperty.call(salida.registros[0], 'shipment_id'));
  });
}

const CUERPOS_QUE_NO_SON_LISTA = [
  ['null', null],
  ['objeto vacio', {}],
  ['objeto con datos', { detail: 'Not found' }],
  ['objeto con una lista dentro', { items: [envio(1)] }],
  ['texto que no es JSON', 'Internal Server Error {'],
  ['texto con una lista JSON dentro', JSON.stringify([envio(1)])],
  ['texto vacio', ''],
  ['numero', 5],
  ['cero', 0],
  ['verdadero', true],
  ['falso', false]
];

for (const [descripcion, cuerpo] of CUERPOS_QUE_NO_SON_LISTA) {
  test('200 con ' + descripcion + ' como cuerpo: error_de_contrato, detener y recibidos 0', () => {
    assert.deepEqual(sinMotivos(validarConsulta(respuesta(200, cuerpo))), {
      accion: 'detener',
      recibidos: 0,
      omitidos: 0,
      para_calcular: [],
      registros: [{ etapa: 'consulta', categoria: 'error_de_contrato', motivo: MOTIVO_LIBRE, accion: 'detener' }]
    });
  });
}

test('la clasificacion de la consulta barre los codigos 0-999 y coincide con el oraculo', () => {
  for (let codigo = 0; codigo <= 999; codigo++) {
    const entrada = entradaDe(respuesta(codigo, codigo === 200 ? [] : null));
    const real = sinMotivos(validar(entrada));
    assert.deepEqual(real, validacionEsperada(entrada), 'codigo ' + codigo);
    for (const registro of real.registros) {
      assert.ok(CATEGORIAS.includes(registro.categoria));
      assert.notEqual(registro.categoria, CATEGORIA_RESERVADA);
    }
  }
});

// ---------------------------------------------------------------------------
// Entradas fuera del contrato: la funcion es total (no lanza) y se detiene
// ---------------------------------------------------------------------------

test('fuera del contrato: una llamada o una entrada malformada no lanza y detiene como resultado_inesperado', () => {
  const malformadas = [
    undefined, null, [], 'x', 5, true, {},
    { referencia_us: REFERENCIA_US },
    { referencia_us: REFERENCIA_US, consulta: null },
    { referencia_us: REFERENCIA_US, consulta: [] },
    { referencia_us: REFERENCIA_US, consulta: 'respuesta' },
    { referencia_us: REFERENCIA_US, consulta: {} },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'otra' } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'fallo' } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'fallo', fallo: 'otro' } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'respuesta' } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'respuesta', codigo_http: '200', cuerpo: [] } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'respuesta', codigo_http: 200.5, cuerpo: [] } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'respuesta', codigo_http: null, cuerpo: [] } },
    { referencia_us: REFERENCIA_US, consulta: { tipo: 'respuesta', codigo_http: [200], cuerpo: [] } }
  ];
  for (const entrada of malformadas) {
    const salida = llamar(funciones.validar, entrada);
    afirmarSalidaDeValidar(salida);
    assert.equal(salida.accion, 'detener', JSON.stringify(entrada));
    assert.equal(salida.registros[0].categoria, 'resultado_inesperado', JSON.stringify(entrada));
  }
});

test('fuera del contrato: una referencia_us que no es un instante valido detiene una lista no vacia', () => {
  for (const referencia of [undefined, null, 5, '', 'abc', '01', '+5', '1.5', ' 5', '5 ', '-0', '1e3']) {
    const entrada = { consulta: respuesta(200, [envio(1)]) };
    if (referencia !== undefined) {
      entrada.referencia_us = referencia;
    }
    const salida = validar(entrada);
    assert.equal(salida.accion, 'detener', String(referencia));
    assert.equal(salida.registros[0].categoria, 'resultado_inesperado');
    assert.equal(salida.recibidos, 1);
  }
  // Con una lista vacia la referencia no interviene.
  const vacia = validar({ consulta: respuesta(200, []) });
  assert.equal(vacia.accion, 'continuar');
});

// ---------------------------------------------------------------------------
// (3) Elementos que no son objetos JSON
// ---------------------------------------------------------------------------

for (const [descripcion, elemento] of [['null', null], ['una lista', []], ['una lista con un objeto', [envio(9)]],
  ['un texto', 'x'], ['un numero', 3], ['un booleano', false]]) {
  test('un elemento que es ' + descripcion + ': error_de_contrato (comprobacion 3) con recibidos 0', () => {
    const lista = [envio(1), elemento, envio(2)];
    assert.deepEqual(sinMotivos(validarConsulta(respuesta(200, lista))), parada(0, {
      etapa: 'consulta',
      categoria: 'error_de_contrato'
    }));
  });
}

// ---------------------------------------------------------------------------
// Orden de las comprobaciones: una prueba por cada una con un error posterior
// ---------------------------------------------------------------------------

test('orden (1): un 503 con una lista llena de errores de contrato se registra como la consulta fallida', () => {
  const lista = [null, { id: 'malo' }, envio(1), envio(1)];
  const salida = validarConsulta(respuesta(503, lista));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.registros[0].categoria, 'resultado_inesperado');
  assert.equal(salida.registros[0].codigo_http, 503);
});

test('orden (2): el cuerpo que no es una lista se registra antes que cualquier error de elementos', () => {
  const salida = validarConsulta(respuesta(200, { items: [null, { id: 'malo' }] }));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
  assert.equal(salida.recibidos, 0);
});

test('orden (3): un elemento que no es objeto gana a ids invalidos, duplicados y propiedades ausentes', () => {
  const lista = [
    envio(1, { id: 'no-es-uuid' }), // (4)
    envio(2), envio(2), // (5)
    { id: uuid(3) }, // (6)
    null // (3), el ultimo de la lista
  ];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.recibidos, 0, 'no es una lista de objetos');
  assert.ok(!('shipment_id' in salida.registros[0]));
});

test('orden (4): un id invalido gana a los duplicados y a las propiedades ausentes, aunque este despues', () => {
  const lista = [
    { id: uuid(1) }, // (6)
    { id: uuid(1), assigned_at: null, estimated_delivery: null, priority: null }, // (5)
    envio(3, { id: 'no-es-uuid' }) // (4)
  ];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.recibidos, 3, 'recibidos es la longitud de la lista de objetos');
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
  assert.ok(!('shipment_id' in salida.registros[0]), 'sin shipment_id: el id no es valido');
});

test('orden (4): un elemento sin la clave id es error de contrato y tampoco lleva shipment_id', () => {
  const sinId = envio(1);
  delete sinId.id;
  const salida = validarConsulta(respuesta(200, [envio(2), sinId]));
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
  assert.ok(!('shipment_id' in salida.registros[0]));
  assert.equal(salida.recibidos, 2);
});

test('orden (5): los duplicados ganan a las propiedades ausentes, aunque estas esten antes', () => {
  const lista = [
    { id: uuid(1) }, // (6) en el primer elemento
    envio(2),
    envio(3),
    envio(2) // (5) duplicado del segundo
  ];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
  assert.equal(salida.registros[0].shipment_id, uuid(2));
  assert.equal(salida.recibidos, 4);
});

test('orden (5): el registro lleva el id del primer elemento que repite a uno anterior, tal como se recibio', () => {
  const a = uuid(10).toUpperCase();
  const b = uuid(11);
  const lista = [
    envio(10, { id: a }), // A
    envio(11, { id: b }), // B
    envio(10, { id: uuid(10) }), // a minusculas: primero que repite a uno anterior (indice 2)
    envio(11, { id: b.toUpperCase() }) // B mayusculas: tambien repite, pero va despues
  ];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.registros[0].shipment_id, uuid(10), 'id del indice 2, con su capitalizacion original');
  assert.notEqual(salida.registros[0].shipment_id, a);
});

test('orden (5): dos elementos con el mismo id y distinta capitalizacion son un error de contrato global', () => {
  const id = 'AAAAAAAA-bbbb-4CCC-8ddd-EEEEEEEEEEEE';
  const lista = [envio(1, { id }), envio(2, { id: id.toLowerCase() })];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.accion, 'detener');
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
  assert.equal(salida.registros[0].shipment_id, id.toLowerCase());
  assert.deepEqual(salida.para_calcular, []);
});

test('orden (5): el duplicado cuenta aunque uno de los dos Shipments se fuera a omitir por sus datos', () => {
  const lista = [envio(1), envio(1, { assigned_at: null, priority: 'urgent' })];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.accion, 'detener');
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
});

test('orden (6): una propiedad ausente gana a cualquier problema de datos, y se informa el primer elemento de la lista', () => {
  const sinPriority = envio(2);
  delete sinPriority.priority;
  const sinFecha = envio(3);
  delete sinFecha.assigned_at;
  const lista = [
    envio(1, { assigned_at: 'basura', estimated_delivery: null, priority: 'urgent' }), // solo datos
    sinPriority, // primero con propiedad ausente
    sinFecha
  ];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.registros[0].categoria, 'error_de_contrato');
  assert.equal(salida.registros[0].shipment_id, uuid(2));
  assert.equal(salida.recibidos, 3);
});

test('orden (6): dentro de un elemento, las propiedades se comprueban como assigned_at, estimated_delivery y priority', () => {
  // La redaccion del motivo no es contrato; se comprueba solo que nombra la primera propiedad ausente.
  const nombraLaPrimera = (propiedades, esperada) => {
    const elemento = { id: uuid(1) };
    for (const propiedad of ['assigned_at', 'estimated_delivery', 'priority']) {
      if (!propiedades.includes(propiedad)) elemento[propiedad] = 'x';
    }
    const registro = validarConsulta(respuesta(200, [elemento])).registros[0];
    assert.equal(registro.categoria, 'error_de_contrato');
    assert.ok(registro.motivo.includes(esperada), registro.motivo);
  };
  nombraLaPrimera(['assigned_at', 'estimated_delivery', 'priority'], 'assigned_at');
  nombraLaPrimera(['estimated_delivery', 'priority'], 'estimated_delivery');
  nombraLaPrimera(['priority'], 'priority');
});

test('una propiedad presente pero nula no es un error de contrato: se omite el Shipment', () => {
  const lista = [envio(1, { assigned_at: null }), envio(2, { estimated_delivery: null }), envio(3, { priority: null })];
  const salida = validarConsulta(respuesta(200, lista));
  assert.equal(salida.accion, 'continuar');
  assert.equal(salida.omitidos, 3);
  assert.deepEqual(salida.registros.map((r) => r.motivo),
    ['assigned_at_no_interpretable', 'estimated_delivery_no_interpretable', 'priority_invalida']);
});

test('una lista con errores de contrato no envia nada a calculo aunque tenga Shipments validos', () => {
  const sinPriority = envio(4);
  delete sinPriority.priority;
  const salida = validarConsulta(respuesta(200, [envio(1), envio(2), envio(3, { assigned_at: null }), sinPriority]));
  assert.equal(salida.accion, 'detener');
  assert.deepEqual(salida.para_calcular, []);
  assert.equal(salida.omitidos, 0, 'tampoco se cuentan omisiones de una lista parcialmente validada');
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.recibidos, 4);
});

// ---------------------------------------------------------------------------
// recibidos
// ---------------------------------------------------------------------------

test('recibidos es la longitud de la lista de objetos y 0 en cualquier otro caso', () => {
  for (const n of [0, 1, 2, 5, 17]) {
    const lista = Array.from({ length: n }, (_, i) => envio(i + 1));
    assert.equal(validarConsulta(respuesta(200, lista)).recibidos, n);
  }
  assert.equal(validarConsulta(fallo('timeout')).recibidos, 0);
  assert.equal(validarConsulta(fallo('comunicacion')).recibidos, 0);
  assert.equal(validarConsulta(respuesta(503, [envio(1)])).recibidos, 0);
  assert.equal(validarConsulta(respuesta(200, { a: 1 })).recibidos, 0);
  assert.equal(validarConsulta(respuesta(200, 'texto')).recibidos, 0);
  assert.equal(validarConsulta(respuesta(200, [envio(1), null])).recibidos, 0);
  // Una lista de objetos con un error de las comprobaciones 4 a 6 conserva su longitud.
  assert.equal(validarConsulta(respuesta(200, [envio(1), envio(1)])).recibidos, 2);
  assert.equal(validarConsulta(respuesta(200, [envio(1, { id: 'x' }), envio(2), envio(3)])).recibidos, 3);
});

// ---------------------------------------------------------------------------
// UUID
// ---------------------------------------------------------------------------

const UUID_VALIDOS = [
  '12345678-1234-1234-1234-123456789abc',
  '12345678-1234-1234-1234-123456789ABC',
  'AbCdEf01-2345-6789-aBcD-eF0123456789',
  '00000000-0000-0000-0000-000000000000',
  'ffffffff-ffff-ffff-ffff-ffffffffffff',
  'FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF',
  // Sin restriccion de version ni de variante: 7 y 0 (variante NCS) tambien son validos.
  '12345678-1234-7234-0234-123456789abc',
  '12345678-1234-f234-f234-123456789abc'
];

for (const id of UUID_VALIDOS) {
  test('UUID valido ' + id + ': se acepta y shipment_id conserva la capitalizacion original', () => {
    const salida = validarConsulta(respuesta(200, [envio(1, { id })]));
    assert.equal(salida.accion, 'continuar');
    assert.equal(salida.para_calcular[0].shipment_id, id);
  });
}

const UUID_INVALIDOS = [
  ['texto vacio', ''],
  ['palabra', 'abc'],
  ['sin guiones', '12345678123412341234123456789abc'],
  ['35 caracteres', '12345678-1234-1234-1234-123456789ab'],
  ['37 caracteres', '12345678-1234-1234-1234-123456789abcd'],
  ['guiones fuera de lugar', '1234567-81234-1234-1234-123456789abc'],
  ['guion de mas', '12345678-1234-1234-1234-1234-56789abc'],
  ['caracter no hexadecimal g', '12345678-1234-1234-1234-123456789abg'],
  ['caracter no hexadecimal en el primer grupo', 'g2345678-1234-1234-1234-123456789abc'],
  ['entre llaves', '{12345678-1234-1234-1234-123456789abc}'],
  ['prefijo urn:uuid:', 'urn:uuid:12345678-1234-1234-1234-123456789abc'],
  ['espacio al principio', ' 12345678-1234-1234-1234-123456789abc'],
  ['espacio al final', '12345678-1234-1234-1234-123456789abc '],
  ['salto de linea al final', '12345678-1234-1234-1234-123456789abc\n'],
  ['letra de ancho completo', '12345678-1234-1234-1234-123456789ab\uff43'],
  ['digito arabigo-indico', '12345678-1234-1234-1234-12345678\u0669abc'],
  ['guion tipografico', '12345678\u20131234-1234-1234-123456789abc'],
  ['grupos de longitud 8-4-4-4-11', '12345678-1234-1234-1234-123456789ab'],
  ['grupos de longitud 8-4-4-5-11', '12345678-1234-1234-12345-12345678abc'],
  ['id numerico', 12345678],
  ['id nulo', null],
  ['id booleano', true],
  ['id objeto', {}],
  ['id lista', []],
  ['id lista con un uuid', ['12345678-1234-1234-1234-123456789abc']]
];

for (const [descripcion, id] of UUID_INVALIDOS) {
  test('id invalido (' + descripcion + '): error_de_contrato, detener y sin shipment_id', () => {
    const salida = validarConsulta(respuesta(200, [envio(1), envio(2, { id })]));
    assert.equal(salida.accion, 'detener');
    assert.equal(salida.registros[0].categoria, 'error_de_contrato');
    assert.equal(salida.registros[0].etapa, 'consulta');
    assert.ok(!('shipment_id' in salida.registros[0]));
    assert.equal(salida.recibidos, 2);
  });
}

test('ids que difieren en un solo digito hexadecimal no son duplicados', () => {
  const lista = [envio(1, { id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa' }), envio(2, { id: 'AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAB' })];
  assert.equal(validarConsulta(respuesta(200, lista)).accion, 'continuar');
});

// ---------------------------------------------------------------------------
// Contraste con el oraculo y totalidad
// ---------------------------------------------------------------------------

function capitalizacionAleatoria(prng, texto) {
  let resultado = '';
  for (const caracter of texto) {
    resultado += prng.entero(0, 1) === 1 ? caracter.toUpperCase() : caracter.toLowerCase();
  }
  return resultado;
}

function elementoAleatorio(prng, indice, idsUsados) {
  const asignados = ['2026-01-15T12:00:00Z', '2026-01-15T12:00:00Z', '2026-01-15T14:59:59.999999Z',
    '2026-01-15T15:00:00Z', '2026-01-15T15:00:00.000001Z', '2026-01-15T07:00:00-05:00', null, 'basura', 5,
    '2026-02-30T00:00:00Z', '', '2026-01-15 12:00:00', '0001-01-01T00:00:00Z'];
  const estimados = ['2026-01-15T16:00:00Z', '2026-01-15T16:00:00Z', '2026-01-15T12:00:00Z', '2026-01-15T11:00:00Z',
    '2026-01-15T19:00:00.5Z', '2026-01-15T12:00:00.000001Z', null, 'basura', 7, '9999-12-31T23:59:59.999999Z'];
  const prioridades = ['normal', 'high', 'critical', 'normal', 'critical', 'Critical', 'high ', null, 5, 'urgent', '', {}, [], true];
  const elemento = {};
  const r = prng.entero(0, 60);
  if (r !== 1) {
    let id;
    if (r === 0) {
      id = prng.elegir(['no-uuid', '', null, 5, uuid(indice) + 'x']);
    } else if (r <= 4 && idsUsados.length > 0) {
      id = capitalizacionAleatoria(prng, prng.elegir(idsUsados));
    } else {
      id = capitalizacionAleatoria(prng, uuid(indice * 1000 + prng.entero(0, 999)));
    }
    elemento.id = id;
    if (typeof id === 'string') idsUsados.push(id);
  }
  if (prng.entero(0, 50) !== 0) elemento.assigned_at = prng.elegir(asignados);
  if (prng.entero(0, 50) !== 0) elemento.estimated_delivery = prng.elegir(estimados);
  if (prng.entero(0, 50) !== 0) elemento.priority = prng.elegir(prioridades);
  if (prng.entero(0, 3) === 0) elemento.status = 'in_transit';
  if (prng.entero(0, 3) === 0) elemento.delay_risk_score = prng.elegir([null, 0.5]);
  return elemento;
}

function consultaAleatoria(prng) {
  const tipo = prng.entero(0, 60);
  if (tipo === 0) return fallo(prng.elegir(['timeout', 'comunicacion']));
  if (tipo === 1) return respuesta(prng.elegir([400, 401, 403, 404, 500, 503, 302]), [envio(1)]);
  if (tipo === 2) return respuesta(200, prng.elegir([null, {}, 'texto', 5, true]));
  const longitud = prng.entero(0, 7);
  const idsUsados = [];
  const lista = [];
  for (let i = 0; i < longitud; i++) {
    lista.push(prng.entero(0, 80) === 0 ? prng.elegir([null, [], 'x', 3, false]) : elementoAleatorio(prng, i + 1, idsUsados));
  }
  return respuesta(200, lista);
}

test('3000 consultas aleatorias dentro del contrato coinciden con el oraculo independiente', () => {
  const prng = crearPrng(19122026);
  const vistos = { continuar: 0, detener: 0, omitidos: 0, validos: 0 };
  for (let i = 0; i < 3000; i++) {
    const entrada = entradaDe(consultaAleatoria(prng));
    const real = sinMotivos(validar(entrada));
    assert.deepEqual(real, validacionEsperada(entrada), JSON.stringify(entrada));
    vistos[real.accion] += 1;
    vistos.omitidos += real.omitidos;
    vistos.validos += real.para_calcular.length;
  }
  // El generador ejercita todas las ramas en cantidad suficiente.
  assert.ok(vistos.continuar > 1000 && vistos.detener > 150, JSON.stringify(vistos));
  assert.ok(vistos.omitidos > 300 && vistos.validos > 300, JSON.stringify(vistos));
});

function valorBasura(prng, profundidad) {
  const simples = [null, true, false, 0, 1, -1, 1.5, 1e308, 'x', '', 'null', '200', [], {}, [null], [[]], { a: 1 }, 'a'.repeat(300)];
  if (profundidad <= 0 || prng.entero(0, 2) === 0) return prng.elegir(simples);
  if (prng.entero(0, 1) === 0) {
    return Array.from({ length: prng.entero(0, 4) }, () => valorBasura(prng, profundidad - 1));
  }
  const objeto = {};
  for (const clave of prng.elegir([['id', 'assigned_at'], ['tipo', 'codigo_http', 'cuerpo'], ['a', 'b', 'priority'], ['estimated_delivery']])) {
    objeto[clave] = valorBasura(prng, profundidad - 1);
  }
  return objeto;
}

test('la funcion es total: 3000 entradas con basura JSON no lanzan y devuelven una estructura del contrato', () => {
  const prng = crearPrng(424242);
  for (let i = 0; i < 3000; i++) {
    let entrada;
    switch (prng.entero(0, 3)) {
      case 0: entrada = valorBasura(prng, 3); break;
      case 1: entrada = { referencia_us: valorBasura(prng, 1), consulta: valorBasura(prng, 3) }; break;
      case 2: entrada = entradaDe({ tipo: 'respuesta', codigo_http: 200, cuerpo: valorBasura(prng, 3) }); break;
      default: entrada = entradaDe(respuesta(200, Array.from({ length: prng.entero(0, 4) }, () => valorBasura(prng, 2)))); break;
    }
    const salida = llamar(funciones.validar, entrada);
    afirmarSalidaDeValidar(salida);
  }
});

test('la validacion no usa Date', () => {
  assert.deepEqual(leerDelContexto(contexto, 'globalThis.__usosDeDate'), []);
});
