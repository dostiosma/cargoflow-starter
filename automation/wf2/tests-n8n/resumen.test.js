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

function extraer(texto, inicio, fin) {
  const posicionInicio = texto.indexOf(inicio);
  assert.notEqual(posicionInicio, -1);

  const desde = posicionInicio + inicio.length;
  const posicionFin = texto.indexOf(fin, desde);
  assert.notEqual(posicionFin, -1);

  return texto.slice(desde, posicionFin).trim();
}

const fragmento = extraer(
  logica,
  '// ==== FRAGMENTO clasificacion ====',
  '// ==== FIN FRAGMENTO clasificacion ===='
);

const adaptador = extraer(
  adaptadores,
  '// ==== ADAPTADOR resumen ====',
  '// ==== FIN ADAPTADOR resumen ===='
);

const shipments = ids => ids.map(id => ({
  shipment_id: id
}));

function crearValidacion(recibidos, omitidos, ids) {
  return {
    accion: 'continuar',
    recibidos,
    omitidos,
    para_calcular: shipments(ids),
    registros: Array.from({ length: omitidos }, (_, i) => ({
      etapa: 'validacion',
      shipment_id: `omitido-${i + 1}`,
      categoria: 'omitido_por_datos',
      motivo: 'assigned_at_no_interpretable',
      accion: 'omitir'
    }))
  };
}

function crearResultado(id, categoria) {
  const datos = {
    riesgo_actualizado: {
      actualizado: true,
      codigo_http: 200
    },
    estado_cambiado: {
      actualizado: false,
      codigo_http: 400
    },
    shipment_inexistente: {
      actualizado: false,
      codigo_http: 404
    }
  }[categoria];

  if (!datos) {
    throw new Error(`Categoría de prueba desconocida: ${categoria}`);
  }

  return {
    accion: 'continuar',
    actualizado: datos.actualizado,
    registro: {
      etapa: 'actualizacion',
      shipment_id: id,
      categoria,
      codigo_http: datos.codigo_http,
      motivo: 'resultado de prueba',
      accion: 'continuar'
    }
  };
}

function ejecutar(validacion, itemsEntrada, opciones = {}) {
  const programa = new vm.Script(
    `(function () {\n${fragmento}\n\n${adaptador}\n})()`
  );

  const itemsValidacion = Object.prototype.hasOwnProperty.call(
    opciones, 'itemsValidacion'
  )
    ? opciones.itemsValidacion
    : [{ json: validacion }];

  return programa.runInNewContext({
    $input: {
      all: () => itemsEntrada
    },
    $(nombre) {
      assert.equal(nombre, 'validación');

      return {
        isExecuted: opciones.isExecuted ?? true,
        all: () => itemsValidacion
      };
    }
  });
}

function json(salida) {
  return JSON.parse(JSON.stringify(salida));
}

test('lista vacía produce los cuatro contadores en cero', () => {
  const validacion = crearValidacion(0, 0, []);

  const salida = ejecutar(
    validacion,
    [{ json: validacion }]
  );

  assert.equal(salida.length, 1);
  assert.deepEqual(json(salida[0].json), {
    recibidos: 0,
    omitidos: 0,
    patch_intentados: 0,
    actualizados: 0
  });
});

test('todos omitidos producen resumen sin PATCH', () => {
  const validacion = crearValidacion(3, 3, []);

  const salida = ejecutar(
    validacion,
    [{ json: validacion }]
  );

  assert.deepEqual(json(salida[0].json), {
    recibidos: 3,
    omitidos: 3,
    patch_intentados: 0,
    actualizados: 0
  });
});

test('pasada mixta produce 7 recibidos, 2 omitidos y 3 actualizados', () => {
  const validacion = crearValidacion(
    7,
    2,
    ['A', 'B', 'C', 'D', 'E']
  );

  const resultados = [
    crearResultado('A', 'riesgo_actualizado'),
    crearResultado('B', 'riesgo_actualizado'),
    crearResultado('C', 'estado_cambiado'),
    crearResultado('D', 'shipment_inexistente'),
    crearResultado('E', 'riesgo_actualizado')
  ];

  const salida = ejecutar(
    validacion,
    resultados.map(resultado => ({ json: resultado }))
  );

  assert.equal(salida.length, 1);
  assert.deepEqual(json(salida[0].json), {
    recibidos: 7,
    omitidos: 2,
    patch_intentados: 5,
    actualizados: 3
  });
});

test('400 y 404 cuentan como PATCH intentados, no actualizados', () => {
  const validacion = crearValidacion(2, 0, ['A', 'B']);

  const resultados = [
    crearResultado('A', 'estado_cambiado'),
    crearResultado('B', 'shipment_inexistente')
  ];

  const salida = ejecutar(
    validacion,
    resultados.map(resultado => ({ json: resultado }))
  );

  assert.deepEqual(json(salida[0].json), {
    recibidos: 2,
    omitidos: 0,
    patch_intentados: 2,
    actualizados: 0
  });
});

test('la cantidad incorrecta de resultados provoca un error', () => {
  const validacion = crearValidacion(3, 0, ['A', 'B', 'C']);

  assert.throws(
    () => ejecutar(
      validacion,
      [
        { json: crearResultado('A', 'riesgo_actualizado') },
        { json: crearResultado('B', 'riesgo_actualizado') }
      ]
    ),
    /cantidad de resultados/
  );
});

test('la salida done debe conservar el orden de los Shipments', () => {
  const validacion = crearValidacion(3, 0, ['A', 'B', 'C']);

  const resultados = [
    crearResultado('B', 'riesgo_actualizado'),
    crearResultado('A', 'riesgo_actualizado'),
    crearResultado('C', 'riesgo_actualizado')
  ];

  assert.throws(
    () => ejecutar(
      validacion,
      resultados.map(resultado => ({ json: resultado }))
    ),
    /no corresponde al Shipment esperado/
  );
});

test('un Shipment duplicado en done provoca un error', () => {
  const validacion = crearValidacion(3, 0, ['A', 'B', 'C']);

  const resultados = [
    crearResultado('A', 'riesgo_actualizado'),
    crearResultado('B', 'riesgo_actualizado'),
    crearResultado('B', 'riesgo_actualizado')
  ];

  assert.throws(
    () => ejecutar(
      validacion,
      resultados.map(resultado => ({ json: resultado }))
    ),
    /no corresponde al Shipment esperado/
  );
});

test('un resultado con accion detener no produce resumen', () => {
  const validacion = crearValidacion(1, 0, ['A']);

  const resultado = crearResultado('A', 'riesgo_actualizado');
  resultado.accion = 'detener';

  assert.throws(
    () => ejecutar(validacion, [{ json: resultado }]),
    /no cumple el contrato/
  );
});

test('un resultado con propiedades adicionales se rechaza', () => {
  const validacion = crearValidacion(1, 0, ['A']);

  const resultado = crearResultado('A', 'riesgo_actualizado');
  resultado.campo_extra = true;

  assert.throws(
    () => ejecutar(validacion, [{ json: resultado }]),
    /no cumple el contrato/
  );
});

test('un resultado con categoria no continuable se rechaza', () => {
  const validacion = crearValidacion(1, 0, ['A']);

  const resultado = crearResultado('A', 'riesgo_actualizado');
  resultado.registro.categoria = 'resultado_incierto';

  assert.throws(
    () => ejecutar(validacion, [{ json: resultado }]),
    /categoría y el código HTTP/
  );
});

test('un indicador actualizado inconsistente se rechaza', () => {
  const validacion = crearValidacion(1, 0, ['A']);

  const resultado = crearResultado('A', 'riesgo_actualizado');
  resultado.actualizado = false;

  assert.throws(
    () => ejecutar(validacion, [{ json: resultado }]),
    /indicador actualizado/
  );
});

test('la ausencia de ejecucion de validación provoca un error', () => {
  assert.throws(
    () => ejecutar(
      crearValidacion(0, 0, []),
      [{ json: {} }],
      { isExecuted: false }
    ),
    /nodo validación no se ha ejecutado/
  );
});

test('más de un ítem de validación provoca un error', () => {
  const validacion = crearValidacion(0, 0, []);

  assert.throws(
    () => ejecutar(
      validacion,
      [{ json: validacion }],
      {
        itemsValidacion: [
          { json: validacion },
          { json: validacion }
        ]
      }
    ),
    /exactamente un ítem/
  );
});

test('validación con omitidos inconsistentes provoca un error', () => {
  const validacion = crearValidacion(3, 1, ['A', 'B']);
  validacion.registros = [];

  assert.throws(
    () => ejecutar(validacion, [{ json: validacion }]),
    /contadores de validación/
  );
});

test('validación con acción detener no produce resumen', () => {
  const validacion = crearValidacion(0, 0, []);
  validacion.accion = 'detener';

  assert.throws(
    () => ejecutar(validacion, [{ json: validacion }]),
    /salida de validación/
  );
});

test('para_calcular vacía exige un único ítem de entrada directo', () => {
  const validacion = crearValidacion(0, 0, []);

  assert.throws(
    () => ejecutar(validacion, []),
    /ruta sin Shipments válidos/
  );
});

test('un resultado done que no es un objeto JSON se rechaza', () => {
  const validacion = crearValidacion(1, 0, ['A']);

  assert.throws(
    () => ejecutar(validacion, [{ json: null }]),
    /no es JSON/
  );
});

test('código HTTP inconsistente con categoría se rechaza', () => {
  const validacion = crearValidacion(1, 0, ['A']);

  const resultado = crearResultado('A', 'estado_cambiado');
  resultado.registro.codigo_http = 404;

  assert.throws(
    () => ejecutar(validacion, [{ json: resultado }]),
    /categoría y el código HTTP/
  );
});
