'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '../../..');

function extraerBloque(archivo, apertura, cierre) {
  const lineas = fs.readFileSync(archivo, 'utf8')
    .split('\n')
    .map(linea => linea.endsWith('\r') ? linea.slice(0, -1) : linea);

  const inicios = lineas
    .map((linea, i) => linea === apertura ? i : -1)
    .filter(i => i !== -1);

  const finales = lineas
    .map((linea, i) => linea === cierre ? i : -1)
    .filter(i => i !== -1);

  assert.equal(inicios.length, 1);
  assert.equal(finales.length, 1);
  assert.ok(finales[0] > inicios[0]);

  return lineas.slice(inicios[0] + 1, finales[0]).join('\n');
}

const archivoLogica = path.join(ROOT, 'automation/wf2/wf2-logic.js');
const archivoAdaptadores = path.join(ROOT, 'automation/wf2/wf2-n8n-adapters.js');

const fragmento = extraerBloque(
  archivoLogica,
  '// ==== FRAGMENTO validacion ====',
  '// ==== FIN FRAGMENTO validacion ===='
);

const adaptador = extraerBloque(
  archivoAdaptadores,
  '// ==== ADAPTADOR validacion ====',
  '// ==== FIN ADAPTADOR validacion ===='
);

const programa = new vm.Script(
  `(function () {\n${fragmento}\n\n${adaptador}\n})()`
);

const SHIPMENT_ID = '12345678-1234-1234-1234-123456789abc';

const REFERENCIA_US = (
  BigInt(Date.parse('2026-12-31T11:00:00.000Z')) * 1000n
).toString();

function crearShipment() {
  return {
    id: SHIPMENT_ID,
    assigned_at: '2026-12-31T10:00:00Z',
    estimated_delivery: '2026-12-31T12:00:00Z',
    priority: 'normal'
  };
}

function ejecutar(itemsHttp, opciones = {}) {
  const itemsReferencia = opciones.itemsReferencia ?? [
    { json: { referencia_us: REFERENCIA_US } }
  ];

  const isExecuted = opciones.isExecuted ?? true;

  return programa.runInNewContext({
    $input: {
      all() {
        return itemsHttp;
      }
    },
    $(nombre) {
      assert.equal(nombre, 'referencia');

      return {
        isExecuted,
        all() {
          return itemsReferencia;
        }
      };
    }
  });
}

function respuesta(body, adicionales = {}) {
  return {
    json: {
      headers: { 'content-type': 'application/json' },
      statusCode: 200,
      statusMessage: 'OK',
      body,
      ...adicionales
    }
  };
}

function ejecutarLlamada(itemsHttp, opciones = {}) {
  const adaptadorInspeccion = adaptador.replace(
    'const salidaValidacion = validar({',
    'return llamadaValidacion;\nconst salidaValidacion = validar({'
  );

  assert.notEqual(adaptadorInspeccion, adaptador);

  const programaInspeccion = new vm.Script(
    `(function () {\n${fragmento}\n\n${adaptadorInspeccion}\n})()`
  );

  const itemsReferencia = opciones.itemsReferencia ?? [
    { json: { referencia_us: REFERENCIA_US } }
  ];

  return programaInspeccion.runInNewContext({
    $input: { all: () => itemsHttp },
    $(nombre) {
      assert.equal(nombre, 'referencia');
      return {
        isExecuted: opciones.isExecuted ?? true,
        all: () => itemsReferencia
      };
    }
  });
}

function obtenerJson(resultado) {
  assert.ok(Array.isArray(resultado));
  assert.equal(resultado.length, 1);
  assert.ok(resultado[0].json);
  return JSON.parse(JSON.stringify(resultado[0].json));
}

test('200 con lista válida produce Shipments para calcular', () => {
  const resultado = obtenerJson(ejecutar([
    respuesta(JSON.stringify([crearShipment()]))
  ]));

  assert.equal(resultado.accion, 'continuar');
  assert.equal(resultado.recibidos, 1);
  assert.equal(resultado.omitidos, 0);
  assert.equal(resultado.para_calcular.length, 1);
  assert.equal(resultado.para_calcular[0].shipment_id, SHIPMENT_ID);
  assert.equal(resultado.para_calcular[0].priority, 'normal');
  assert.equal(resultado.para_calcular[0].referencia_us, REFERENCIA_US);
  assert.deepEqual(resultado.registros, []);
});

test('200 con lista vacía permite continuar', () => {
  const resultado = obtenerJson(ejecutar([
    respuesta('[]')
  ]));

  assert.equal(resultado.accion, 'continuar');
  assert.equal(resultado.recibidos, 0);
  assert.equal(resultado.omitidos, 0);
  assert.deepEqual(resultado.para_calcular, []);
  assert.deepEqual(resultado.registros, []);
});

test('ECONNREFUSED se transforma en fallo de comunicación', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      error: {
        message: 'connect ECONNREFUSED',
        name: 'AxiosError',
        stack: 'stack de prueba',
        code: 'ECONNREFUSED'
      },
      details: {
        message: 'connection refused',
        httpCode: 'ECONNREFUSED',
        body: null,
        context: { itemIndex: 0 }
      }
    }
  }]));

  assert.equal(resultado.accion, 'detener');
  assert.equal(resultado.registros[0].categoria, 'resultado_incierto');
  assert.equal(resultado.registros[0].etapa, 'consulta');
  assert.equal('codigo_http' in resultado.registros[0], false);
});

test('ECONNABORTED con mensaje timeout se clasifica como timeout', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      error: {
        message: 'timeout of 1000ms exceeded',
        name: 'AxiosError',
        stack: 'stack de prueba',
        code: 'ECONNABORTED'
      },
      details: null
    }
  }]));

  assert.equal(resultado.accion, 'detener');
  assert.equal(resultado.registros[0].categoria, 'resultado_incierto');
  assert.match(resultado.registros[0].motivo, /timeout/);
});

test('error textual no se confunde con comunicación', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      error: 'Invalid URL: falta el esquema http'
    }
  }]));

  assert.equal(resultado.accion, 'detener');
  assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
  assert.equal('codigo_http' in resultado.registros[0], false);
});

test('details.httpCode nunca se convierte en código HTTP', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      error: {
        message: 'error de prueba',
        name: 'AxiosError',
        stack: 'stack de prueba',
        code: 'ECONNREFUSED'
      },
      details: {
        message: 'error',
        description: 'descripción del error de prueba',
        httpCode: 503,
        body: null,
        context: { itemIndex: 0 }
      }
    }
  }]));

  assert.equal('codigo_http' in resultado.registros[0], false);
});

test('error desconocido o con propiedades adicionales se rechaza', () => {
  const casos = [
    {
      error: {
        message: 'error desconocido',
        name: 'AxiosError',
        stack: 'stack',
        code: 'ECONNRESET'
      }
    },
    {
      error: {
        message: 'connect ECONNREFUSED',
        name: 'AxiosError',
        stack: 'stack',
        code: 'ECONNREFUSED',
        propiedad_extra: true
      }
    },
    {
      error: {
        message: 'connect ECONNREFUSED',
        name: 'AxiosError',
        stack: 'stack',
        code: 'ECONNREFUSED'
      },
      details: {
        httpCode: 'ECONNREFUSED',
        body: null,
        context: { itemIndex: 0, propiedad_extra: true }
      }
    }
  ];

  for (const json of casos) {
    const resultado = obtenerJson(ejecutar([{ json }]));
    assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
  }
});

test('respuesta con estructura desconocida se rechaza', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      headers: {},
      statusCode: 200,
      statusMessage: 'OK',
      body: '[]',
      propiedad_extra: true
    }
  }]));

  assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
});

test('más de un ítem HTTP produce no_reconocido', () => {
  const resultado = obtenerJson(ejecutar([
    respuesta('[]'),
    respuesta('[]')
  ]));

  assert.equal(resultado.accion, 'detener');
  assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
});

test('referencia no ejecutada provoca un error', () => {
  assert.throws(
    () => ejecutar([respuesta('[]')], { isExecuted: false }),
    /referencia no se ha ejecutado/
  );
});

test('referencia con cardinalidad incorrecta provoca un error', () => {
  assert.throws(
    () => ejecutar([respuesta('[]')], { itemsReferencia: [] }),
    /referencia no produjo un único instante válido/
  );
});

test('503, 600 y 999 conservan el código HTTP recibido', () => {
  for (const codigo of [503, 600, 999]) {
    const resultado = obtenerJson(ejecutar([{
      json: {
        headers: {},
        statusCode: codigo,
        statusMessage: 'Respuesta de prueba',
        body: ''
      }
    }]));

    assert.equal(resultado.accion, 'detener');
    assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
    assert.equal(resultado.registros[0].codigo_http, codigo);
  }
});

test('un texto JSON con lista se interpreta una sola vez', () => {
  const shipment = crearShipment();
  delete shipment.id;

  const resultado = obtenerJson(ejecutar([
    respuesta(JSON.stringify([shipment]))
  ]));

  assert.equal(resultado.registros[0].categoria, 'error_de_contrato');
  assert.match(resultado.registros[0].motivo, /no tiene la propiedad id/);
});

test('un texto JSON que representa un número no se acepta como lista', () => {
  const resultado = obtenerJson(ejecutar([respuesta('42')]));

  assert.equal(resultado.registros[0].categoria, 'error_de_contrato');
  assert.match(resultado.registros[0].motivo, /no es una lista JSON/);
});

test('null JSON y cuerpo vacío conservan significados distintos', () => {
  const resultadoNull = obtenerJson(ejecutar([respuesta('null')]));

  const resultadoVacio = obtenerJson(ejecutar([{
    json: {
      headers: {},
      statusCode: 200,
      statusMessage: 'OK'
    }
  }]));

  assert.equal(resultadoNull.registros[0].categoria, 'error_de_contrato');
  assert.equal(resultadoVacio.registros[0].categoria, 'error_de_contrato');
});

test('un body que ya llega como objeto o array se rechaza', () => {
  for (const body of [{ probe: true }, [{ probe: true }]]) {
    const resultado = obtenerJson(ejecutar([respuesta(body)]));

    assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
    assert.equal('codigo_http' in resultado.registros[0], false);
  }
});

test('cero ítems HTTP produce un resultado inesperado', () => {
  const resultado = obtenerJson(ejecutar([]));

  assert.equal(resultado.accion, 'detener');
  assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
});

test('ECONNABORTED sin mensaje timeout no se reconoce como timeout', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      error: {
        message: 'request aborted',
        name: 'AxiosError',
        stack: 'stack de prueba',
        code: 'ECONNABORTED'
      }
    }
  }]));

  assert.equal(resultado.registros[0].categoria, 'resultado_inesperado');
});


test('null y cuerpo ausente generan llamadas diferentes', () => {
  const llamadaNull = ejecutarLlamada([
    respuesta('null')
  ]);

  const llamadaAusente = ejecutarLlamada([{
    json: {
      headers: {},
      statusCode: 200,
      statusMessage: 'OK'
    }
  }]);

  assert.deepEqual(
    JSON.parse(JSON.stringify(llamadaNull)),
    { tipo: 'respuesta', codigo_http: 200, cuerpo: null }
  );

  assert.deepEqual(
    JSON.parse(JSON.stringify(llamadaAusente)),
    { tipo: 'respuesta', codigo_http: 200, cuerpo: '' }
  );
});

test('error.code prevalece sobre details.httpCode', () => {
  const resultado = obtenerJson(ejecutar([{
    json: {
      error: {
        message: 'connect ECONNREFUSED',
        name: 'AxiosError',
        stack: 'stack de prueba',
        code: 'ECONNREFUSED'
      },
      details: {
        message: 'error',
        httpCode: 503,
        body: null,
        context: { itemIndex: 0 }
      }
    }
  }]));

  assert.equal(resultado.registros[0].categoria, 'resultado_incierto');
  assert.match(resultado.registros[0].motivo, /comunicacion/);
  assert.equal('codigo_http' in resultado.registros[0], false);
});
