const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const logica = fs.readFileSync(
  path.resolve(__dirname, '..', 'wf2-logic.js'),
  'utf8'
);

const adaptadores = fs.readFileSync(
  path.resolve(__dirname, '..', 'wf2-n8n-adapters.js'),
  'utf8'
);

function extraer(texto, marcaInicio, marcaFin) {
  const inicio = texto.indexOf(marcaInicio);
  assert.notEqual(inicio, -1, `No se encontró: ${marcaInicio}`);

  const desde = inicio + marcaInicio.length;
  const fin = texto.indexOf(marcaFin, desde);
  assert.notEqual(fin, -1, `No se encontró: ${marcaFin}`);

  return texto.slice(desde, fin).trim();
}

const fragmento = extraer(
  logica,
  '// ==== FRAGMENTO clasificacion ====',
  '// ==== FIN FRAGMENTO clasificacion ===='
);

const adaptador = extraer(
  adaptadores,
  '// ==== ADAPTADOR clasificacion ====',
  '// ==== FIN ADAPTADOR clasificacion ===='
);

const calculoValido = {
  shipment_id: 'shipment-1',
  delay_risk_score: 0.4,
  delay_risk_score_texto: '0.400000000000000'
};

function ejecutar(itemsHttp, opciones = {}) {
  const programa = new vm.Script(
    `(function () {\n${fragmento}\n\n${adaptador}\n})()`
  );

  const indicesConsultados = [];

  const salida = programa.runInNewContext({
    $input: {
      all: () => itemsHttp
    },
    $(nombre) {
      assert.equal(nombre, 'cálculo');

      return {
        isExecuted: opciones.isExecuted ?? true,
        itemMatching(indice) {
          indicesConsultados.push(indice);

          if (opciones.fallarItemMatching) {
            throw new Error('Vinculación no disponible');
          }

          return Object.prototype.hasOwnProperty.call(
            opciones, 'itemCalculo'
          )
            ? opciones.itemCalculo
            : { json: calculoValido };
        }
      };
    }
  });

  return { salida, indicesConsultados };
}

function respuesta(body, codigoHttp = 200) {
  return {
    json: {
      headers: { 'content-type': 'application/json' },
      statusCode: codigoHttp,
      statusMessage: 'OK',
      body
    }
  };
}

function errorN8n(error, details) {
  const json = { error };

  if (arguments.length > 1) {
    json.details = details;
  }

  return { json };
}

function cuerpoEco(id = 'shipment-1', score = 0.4) {
  return JSON.stringify({
    id,
    delay_risk_score: score
  });
}

test('200 válido clasifica el riesgo como actualizado', () => {
  const { salida, indicesConsultados } = ejecutar([
    respuesta(cuerpoEco())
  ]);

  assert.equal(salida.length, 1);
  assert.equal(salida[0].json.accion, 'continuar');
  assert.equal(salida[0].json.actualizado, true);
  assert.equal(salida[0].json.registro.etapa, 'actualizacion');
  assert.equal(salida[0].json.registro.shipment_id, 'shipment-1');
  assert.equal(salida[0].json.registro.categoria, 'riesgo_actualizado');
  assert.equal(salida[0].json.registro.codigo_http, 200);
  assert.deepEqual(indicesConsultados, [0]);
});

test('200 con id ajeno detiene la pasada por error de contrato', () => {
  const { salida } = ejecutar([
    respuesta(cuerpoEco('shipment-ajeno', 0.4))
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.actualizado, false);
  assert.equal(salida[0].json.registro.categoria, 'error_de_contrato');
  assert.equal(salida[0].json.registro.shipment_id, 'shipment-1');
});

test('200 sin delay_risk_score detiene la pasada', () => {
  const { salida } = ejecutar([
    respuesta(JSON.stringify({ id: 'shipment-1' }))
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'error_de_contrato');
});

test('200 con score diferente al enviado detiene la pasada', () => {
  const { salida } = ejecutar([
    respuesta(cuerpoEco('shipment-1', 0.5))
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'error_de_contrato');
});

test('400 permite continuar y clasifica estado_cambiado', () => {
  const { salida } = ejecutar([
    respuesta('{"detail":"estado cambiado"}', 400)
  ]);

  assert.equal(salida[0].json.accion, 'continuar');
  assert.equal(salida[0].json.actualizado, false);
  assert.equal(salida[0].json.registro.categoria, 'estado_cambiado');
  assert.equal(salida[0].json.registro.codigo_http, 400);
});

test('404 permite continuar y clasifica Shipment inexistente', () => {
  const { salida } = ejecutar([
    respuesta('{"detail":"no encontrado"}', 404)
  ]);

  assert.equal(salida[0].json.accion, 'continuar');
  assert.equal(salida[0].json.registro.categoria, 'shipment_inexistente');
  assert.equal(salida[0].json.registro.codigo_http, 404);
});

test('422 detiene la pasada por error de contrato', () => {
  const { salida } = ejecutar([
    respuesta('{"detail":"body inválido"}', 422)
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'error_de_contrato');
  assert.equal(salida[0].json.registro.codigo_http, 422);
});

test('500 produce resultado incierto y detiene la pasada', () => {
  const { salida } = ejecutar([
    respuesta('error interno', 500)
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_incierto');
  assert.equal(salida[0].json.registro.codigo_http, 500);
});

test('503 produce resultado inesperado y detiene la pasada', () => {
  const { salida } = ejecutar([
    respuesta('servicio no disponible', 503)
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_inesperado');
  assert.equal(salida[0].json.registro.codigo_http, 503);
});

test('ECONNREFUSED prevalece sobre details.httpCode', () => {
  const { salida } = ejecutar([
    errorN8n(
      {
        message: 'connect ECONNREFUSED',
        name: 'Error',
        code: 'ECONNREFUSED'
      },
      {
        message: 'connection refused',
        description: 'descripción del error de prueba',
        httpCode: 503,
        body: null,
        context: { itemIndex: 0 }
      }
    )
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_incierto');
  assert.equal(
    Object.hasOwn(salida[0].json.registro, 'codigo_http'),
    false
  );
});

test('ECONNABORTED con timeout se clasifica como resultado incierto', () => {
  const { salida } = ejecutar([
    errorN8n({
      message: 'timeout of 1000ms exceeded',
      name: 'AxiosError',
      code: 'ECONNABORTED'
    })
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_incierto');
  assert.equal(
    Object.hasOwn(salida[0].json.registro, 'codigo_http'),
    false
  );
});

test('error textual se clasifica como resultado inesperado', () => {
  const { salida } = ejecutar([
    errorN8n('Invalid URL: URL must start with http or https')
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_inesperado');
});

test('más de un ítem HTTP produce resultado inesperado', () => {
  const { salida } = ejecutar([
    respuesta(cuerpoEco()),
    respuesta(cuerpoEco())
  ]);

  assert.equal(salida.length, 1);
  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_inesperado');
});

test('cero ítems HTTP produce resultado inesperado', () => {
  const { salida } = ejecutar([]);

  assert.equal(salida.length, 1);
  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_inesperado');
});

test('body que ya llega como objeto no se reconoce como respuesta HTTP', () => {
  const { salida } = ejecutar([
    respuesta({
      id: 'shipment-1',
      delay_risk_score: 0.4
    })
  ]);

  assert.equal(salida[0].json.accion, 'detener');
  assert.equal(salida[0].json.registro.categoria, 'resultado_inesperado');
});

test('si cálculo no se ejecutó, el adaptador falla', () => {
  assert.throws(
    () => ejecutar(
      [respuesta(cuerpoEco())],
      { isExecuted: false }
    ),
    /nodo cálculo no se ha ejecutado/
  );
});

test('si itemMatching falla, el adaptador no usa otro Shipment', () => {
  assert.throws(
    () => ejecutar(
      [respuesta(cuerpoEco())],
      { fallarItemMatching: true }
    ),
    /Vinculación no disponible/
  );
});

test('si cálculo no entrega un objeto JSON, el adaptador falla', () => {
  assert.throws(
    () => ejecutar(
      [respuesta(cuerpoEco())],
      { itemCalculo: { json: null } }
    ),
    /Shipment vinculado/
  );
});

test('si el resultado de cálculo tiene campos adicionales, falla', () => {
  const itemCalculo = {
    json: {
      ...calculoValido,
      campo_extra: true
    }
  };

  assert.throws(
    () => ejecutar(
      [respuesta(cuerpoEco())],
      { itemCalculo }
    ),
    /estructura inesperada/
  );
});

test('si el score vinculado no es válido, el adaptador falla', () => {
  const itemCalculo = {
    json: {
      ...calculoValido,
      delay_risk_score: 0.5
    }
  };

  assert.throws(
    () => ejecutar(
      [respuesta(cuerpoEco())],
      { itemCalculo }
    ),
    /resultado vinculado de cálculo no es válido/
  );
});
