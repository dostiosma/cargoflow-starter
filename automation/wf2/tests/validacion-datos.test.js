'use strict';

// `validar`: condiciones de datos de cada Shipment (spec, seccion 9: «Datos
// validos para el calculo de WF2», «Orden de evaluacion y condicion
// registrada», «Correspondencia entre la API y el Shipment valido»; seccion
// 14: «Primera condicion incumplida», «Prioridad» y «Contadores del resumen»).
// Referencia fija de las pruebas: 2026-01-15T15:00:00Z.

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, llamar, envio, respuesta, uuid, REFERENCIA_US } = require('./harness');
const { afirmarSalidaDeValidar, MOTIVOS_DE_OMISION } = require('./contratos');

const { funciones } = cargarFragmento('validacion');
const validarLista = (lista, referencia) => {
  const salida = llamar(funciones.validar, {
    referencia_us: referencia === undefined ? REFERENCIA_US : referencia,
    consulta: respuesta(200, lista)
  });
  afirmarSalidaDeValidar(salida);
  return salida;
};
const motivoDeUno = (cambios, referencia) => {
  const salida = validarLista([envio(1, cambios)], referencia);
  assert.equal(salida.accion, 'continuar');
  assert.equal(salida.recibidos, 1);
  return salida.registros.length === 1 ? salida.registros[0].motivo : null;
};

// Valores validos de referencia: asignado 12:00, estimado 16:00, ahora 15:00.
const FUTURO = '2026-01-15T15:00:00.000001Z'; // un microsegundo despues de la referencia

// ---------------------------------------------------------------------------
// Cada condicion se rechaza por separado
// ---------------------------------------------------------------------------

test('un Shipment con datos validos no se omite', () => {
  assert.equal(motivoDeUno({}), null);
});

test('condicion 1: assigned_at nulo o no interpretable', () => {
  for (const valor of [null, 'basura', '', 5, true, {}, [], '2026-01-15', '2026-02-30T00:00:00Z']) {
    assert.equal(motivoDeUno({ assigned_at: valor }), 'assigned_at_no_interpretable', JSON.stringify(valor));
  }
});

test('condicion 1: estimated_delivery nulo o no interpretable (con assigned_at valido)', () => {
  for (const valor of [null, 'basura', '', 5, false, {}, [], '2026-01-15 16:00:00Z', '2026-01-15T16:00:00+0100']) {
    assert.equal(motivoDeUno({ estimated_delivery: valor }), 'estimated_delivery_no_interpretable', JSON.stringify(valor));
  }
});

test('condicion 2: estimated_delivery igual o anterior a assigned_at', () => {
  assert.equal(motivoDeUno({ estimated_delivery: '2026-01-15T12:00:00Z' }), 'estimated_delivery_no_posterior');
  assert.equal(motivoDeUno({ estimated_delivery: '2026-01-15T11:59:59.999999Z' }), 'estimated_delivery_no_posterior');
  assert.equal(motivoDeUno({ estimated_delivery: '2025-01-15T16:00:00Z' }), 'estimated_delivery_no_posterior');
  assert.equal(motivoDeUno({ estimated_delivery: '2026-01-15T12:00:00.000001Z' }), null);
});

test('condicion 3: assigned_at posterior a la referencia se omite; igual o anterior se acepta', () => {
  const estimado = '2026-01-15T19:00:00Z';
  assert.equal(motivoDeUno({ assigned_at: FUTURO, estimated_delivery: estimado }), 'assigned_at_posterior_a_la_referencia');
  assert.equal(motivoDeUno({ assigned_at: '2026-01-15T15:00:00Z', estimated_delivery: estimado }), null, 'igual: valido');
  assert.equal(motivoDeUno({ assigned_at: '2026-01-15T14:59:59.999999Z', estimated_delivery: estimado }), null);
  assert.equal(motivoDeUno({ assigned_at: '2030-01-01T00:00:00Z', estimated_delivery: '2030-01-01T04:00:00Z' }),
    'assigned_at_posterior_a_la_referencia');
});

test('condicion 3: sin tolerancia de reloj, ni siquiera de un milisegundo', () => {
  const referencia = '1768489200000000';
  assert.equal(motivoDeUno({ assigned_at: '2026-01-15T15:00:00.001Z', estimated_delivery: '2026-01-15T19:00:00Z' }, referencia),
    'assigned_at_posterior_a_la_referencia');
  assert.equal(motivoDeUno({ assigned_at: '2026-01-15T15:00:00.001Z', estimated_delivery: '2026-01-15T19:00:00Z' }, '1768489200001000'),
    null);
});

test('condicion 3 usa el instante de referencia recibido, no el reloj: dos referencias dan resultados distintos', () => {
  const cambios = { assigned_at: '2026-01-15T12:00:00Z', estimated_delivery: '2026-01-15T16:00:00Z' };
  assert.equal(motivoDeUno(cambios, '1768478399999999'), 'assigned_at_posterior_a_la_referencia'); // un us antes de las 12:00
  assert.equal(motivoDeUno(cambios, '1768478400000000'), null); // justo las 12:00
});

test('condicion 4: priority nula o fuera del conjunto', () => {
  for (const valor of [null, 'urgent', '', 0, 1, true, {}, [], ['normal']]) {
    assert.equal(motivoDeUno({ priority: valor }), 'priority_invalida', JSON.stringify(valor));
  }
});

// ---------------------------------------------------------------------------
// Prioridad: comparacion exacta, sin normalizar
// ---------------------------------------------------------------------------

for (const priority of ['normal', 'high', 'critical']) {
  test('priority ' + priority + ' se acepta y se conserva exactamente', () => {
    const salida = validarLista([envio(1, { priority })]);
    assert.equal(salida.para_calcular.length, 1);
    assert.equal(salida.para_calcular[0].priority, priority);
  });
}

for (const priority of ['Critical', 'CRITICAL', 'High', 'HIGH', 'Normal', ' high', 'normal ', 'critical ', ' critical', 'high\n',
  '\tnormal', 'critica', 'urgent', 'low', '', ' ', 'norma', 'normalx']) {
  test('priority ' + JSON.stringify(priority) + ' se omite y no se normaliza', () => {
    const salida = validarLista([envio(1, { priority })]);
    assert.equal(salida.para_calcular.length, 0);
    assert.equal(salida.registros[0].motivo, 'priority_invalida');
  });
}

test('critical con un espacio final se omite: no se normaliza ni suma 0.2', () => {
  const salida = validarLista([envio(1, { priority: 'critical ' }), envio(2, { priority: 'critical' })]);
  assert.equal(salida.omitidos, 1);
  assert.equal(salida.registros[0].shipment_id, uuid(1));
  assert.deepEqual(salida.para_calcular.map((s) => s.shipment_id), [uuid(2)]);
});

// ---------------------------------------------------------------------------
// Primera condicion incumplida
// ---------------------------------------------------------------------------

test('un Shipment que incumple todas las condiciones produce un unico registro con la condicion 1 (assigned_at)', () => {
  const salida = validarLista([envio(1, { assigned_at: null, estimated_delivery: null, priority: 'urgent' })]);
  assert.equal(salida.omitidos, 1);
  assert.equal(salida.registros.length, 1);
  assert.equal(salida.registros[0].motivo, 'assigned_at_no_interpretable');
});

test('posicion 1, con assigned_at: ambas fechas invalidas, mas las condiciones posteriores incumplidas', () => {
  assert.equal(motivoDeUno({ assigned_at: 'basura', estimated_delivery: 'basura', priority: 'urgent' }),
    'assigned_at_no_interpretable');
  assert.equal(motivoDeUno({ assigned_at: null, estimated_delivery: '2020-01-01T00:00:00Z', priority: null }),
    'assigned_at_no_interpretable');
});

test('posicion 1, con estimated_delivery: assigned_at valido, y las condiciones 3 y 4 tambien incumplidas', () => {
  // assigned_at es posterior a la referencia (condicion 3) y priority es invalida (4).
  assert.equal(motivoDeUno({ assigned_at: FUTURO, estimated_delivery: 'basura', priority: 'urgent' }),
    'estimated_delivery_no_interpretable');
  assert.equal(motivoDeUno({ assigned_at: '2030-01-01T00:00:00Z', estimated_delivery: null, priority: null }),
    'estimated_delivery_no_interpretable');
});

test('posicion 2: estimated_delivery no posterior, con las condiciones 3 y 4 tambien incumplidas', () => {
  assert.equal(motivoDeUno({ assigned_at: FUTURO, estimated_delivery: '2026-01-15T14:00:00Z', priority: 'urgent' }),
    'estimated_delivery_no_posterior');
  assert.equal(motivoDeUno({ assigned_at: FUTURO, estimated_delivery: FUTURO, priority: null }),
    'estimated_delivery_no_posterior');
});

test('posicion 3: assigned_at posterior a la referencia, con la condicion 4 tambien incumplida', () => {
  assert.equal(motivoDeUno({ assigned_at: FUTURO, estimated_delivery: '2026-01-15T19:00:00Z', priority: 'urgent' }),
    'assigned_at_posterior_a_la_referencia');
  assert.equal(motivoDeUno({ assigned_at: FUTURO, estimated_delivery: '2026-01-15T19:00:00Z', priority: null }),
    'assigned_at_posterior_a_la_referencia');
});

test('posicion 4: solo priority incumple', () => {
  assert.equal(motivoDeUno({ priority: 'urgent' }), 'priority_invalida');
});

test('cada Shipment omitido produce un unico registro con uno de los cinco motivos del contrato', () => {
  const lista = [
    envio(1, { assigned_at: null }),
    envio(2, { estimated_delivery: 'x' }),
    envio(3, { estimated_delivery: '2026-01-15T12:00:00Z' }),
    envio(4, { assigned_at: FUTURO, estimated_delivery: '2026-01-15T19:00:00Z' }),
    envio(5, { priority: 'urgent' })
  ];
  const salida = validarLista(lista);
  assert.equal(salida.omitidos, 5);
  assert.equal(salida.registros.length, 5);
  assert.deepEqual(salida.registros.map((r) => r.motivo), MOTIVOS_DE_OMISION);
  assert.deepEqual(salida.registros.map((r) => r.shipment_id), [uuid(1), uuid(2), uuid(3), uuid(4), uuid(5)]);
});

// ---------------------------------------------------------------------------
// Estructuras exactas
// ---------------------------------------------------------------------------

test('el Shipment valido tiene exactamente las cinco propiedades y la transformacion de la tabla', () => {
  const idMixto = 'AbCdEf01-2345-4789-8aBc-0123456789Ab';
  const salida = validarLista([envio(1, { id: idMixto, priority: 'critical' })]);
  assert.deepEqual(salida.para_calcular, [{
    shipment_id: idMixto,
    asignado_us: '1768478400000000',
    estimado_us: '1768492800000000',
    priority: 'critical',
    referencia_us: REFERENCIA_US
  }]);
});

test('no se copia ninguna otra propiedad del elemento de la API', () => {
  const elemento = envio(1, { extra: 'x', vehicle_id: 'v', driver_id: 'd', delay_risk_score: 0.9, actual_delivery: null });
  const salida = validarLista([elemento]);
  assert.deepEqual(Object.keys(salida.para_calcular[0]).sort(),
    ['asignado_us', 'estimado_us', 'priority', 'referencia_us', 'shipment_id']);
  assert.ok(!JSON.stringify(salida).includes('vehicle_id'));
  assert.ok(!JSON.stringify(salida).includes('"extra"'));
  assert.ok(!JSON.stringify(salida).includes('0.9'));
});

test('referencia_us se copia de la entrada de validar, sin cambios', () => {
  for (const referencia of ['1768489200000000', '0', '-1', '253402300799999999', '9007199254740993', '1768489200000500']) {
    const salida = validarLista([envio(1, { assigned_at: '0001-01-01T00:00:00Z', estimated_delivery: '2026-01-15T16:00:00Z' })],
      referencia);
    // assigned_at en el instante minimo nunca es posterior a la referencia.
    assert.equal(salida.para_calcular.length, 1, referencia);
    assert.equal(salida.para_calcular[0].referencia_us, referencia);
  }
});

test('el registro de omision tiene exactamente etapa, shipment_id, categoria, motivo y accion', () => {
  const registro = validarLista([envio(1, { priority: 'urgent' })]).registros[0];
  assert.deepEqual(registro, {
    etapa: 'validacion',
    shipment_id: uuid(1),
    categoria: 'omitido_por_datos',
    motivo: 'priority_invalida',
    accion: 'omitir'
  });
  assert.ok(!('codigo_http' in registro));
});

test('shipment_id del registro de omision conserva la capitalizacion original', () => {
  const id = uuid(255).toUpperCase();
  const registro = validarLista([envio(1, { id, priority: 'urgent' })]).registros[0];
  assert.equal(registro.shipment_id, id);
});

// ---------------------------------------------------------------------------
// Listas: orden, contadores, vacia y todos omitidos
// ---------------------------------------------------------------------------

test('un Shipment invalido se omite y los demas de la misma lista se procesan, en el orden de la lista', () => {
  const lista = [
    envio(1),
    envio(2, { assigned_at: null }),
    envio(3, { priority: 'critical' }),
    envio(4, { priority: 'urgent' }),
    envio(5, { priority: 'high' }),
    envio(6, { estimated_delivery: null })
  ];
  const salida = validarLista(lista);
  assert.equal(salida.accion, 'continuar');
  assert.equal(salida.recibidos, 6);
  assert.equal(salida.omitidos, 3);
  assert.deepEqual(salida.para_calcular.map((s) => s.shipment_id), [uuid(1), uuid(3), uuid(5)]);
  assert.deepEqual(salida.registros.map((r) => r.shipment_id), [uuid(2), uuid(4), uuid(6)]);
  assert.deepEqual(salida.registros.map((r) => r.motivo),
    ['assigned_at_no_interpretable', 'priority_invalida', 'estimated_delivery_no_interpretable']);
  assert.equal(salida.recibidos, salida.omitidos + salida.para_calcular.length);
});

test('una lista vacia es una pasada correcta: continuar, sin Shipments, con todo en cero', () => {
  assert.deepEqual(validarLista([]), {
    accion: 'continuar',
    recibidos: 0,
    omitidos: 0,
    para_calcular: [],
    registros: []
  });
});

test('una lista cuyos Shipments se omiten todos continua con recibidos igual a omitidos', () => {
  const salida = validarLista([envio(1, { assigned_at: null }), envio(2, { priority: 'x' }), envio(3, { estimated_delivery: 'y' })]);
  assert.equal(salida.accion, 'continuar');
  assert.equal(salida.recibidos, 3);
  assert.equal(salida.omitidos, 3);
  assert.deepEqual(salida.para_calcular, []);
  assert.equal(salida.registros.length, 3);
});

test('sin mutar la lista de la API: validar devuelve estructuras nuevas', () => {
  const lista = [envio(1), envio(2, { assigned_at: null })];
  const antes = JSON.stringify(lista);
  const salida = validarLista(lista);
  assert.equal(JSON.stringify(lista), antes);
  assert.notEqual(salida.para_calcular, lista);
});

test('la lista de Shipments grande conserva el orden y los contadores (500 elementos)', () => {
  const lista = Array.from({ length: 500 }, (_, i) => (i % 7 === 3 ? envio(i + 1, { priority: 'urgent' }) : envio(i + 1)));
  const salida = validarLista(lista);
  const omitidosEsperados = lista.filter((_, i) => i % 7 === 3).length;
  assert.equal(salida.recibidos, 500);
  assert.equal(salida.omitidos, omitidosEsperados);
  assert.equal(salida.para_calcular.length, 500 - omitidosEsperados);
  assert.deepEqual(salida.para_calcular.map((s) => s.shipment_id),
    lista.filter((_, i) => i % 7 !== 3).map((e) => e.id));
});
