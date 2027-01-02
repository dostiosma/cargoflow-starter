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
  '// ==== FRAGMENTO calculo ====',
  '// ==== FIN FRAGMENTO calculo ===='
);

const adaptador = extraer(
  adaptadores,
  '// ==== ADAPTADOR calculo ====',
  '// ==== FIN ADAPTADOR calculo ===='
);

function ejecutar(items) {
  const programa = new vm.Script(
    `(function () {\n${fragmento}\n\n${adaptador}\n})()`
  );

  return programa.runInNewContext({
    $input: {
      all: () => items
    }
  });
}

const shipmentValido = {
  shipment_id: 'shipment-1',
  asignado_us: '0',
  estimado_us: '20',
  priority: 'normal',
  referencia_us: '10'
};

test('un Shipment válido produce exactamente un ítem', () => {
  const salida = ejecutar([{ json: shipmentValido }]);

  assert.equal(salida.length, 1);
  assert.deepEqual(
    JSON.parse(JSON.stringify(salida[0].json)),
    {
      shipment_id: 'shipment-1',
      delay_risk_score: 0.4,
      delay_risk_score_texto: '0.400000000000000'
    }
  );
});

test('la prioridad critical modifica el cálculo canónico', () => {
  const entrada = {
    ...shipmentValido,
    priority: 'critical'
  };

  const salida = ejecutar([{ json: entrada }]);

  assert.equal(salida[0].json.delay_risk_score, 0.6);
  assert.equal(
    salida[0].json.delay_risk_score_texto,
    '0.600000000000000'
  );
});

test('cero ítems provoca un error', () => {
  assert.throws(
    () => ejecutar([]),
    /exactamente un ítem/
  );
});

test('más de un ítem provoca un error', () => {
  assert.throws(
    () => ejecutar([
      { json: shipmentValido },
      { json: shipmentValido }
    ]),
    /exactamente un ítem/
  );
});

test('una entrada que no contiene un objeto JSON provoca un error', () => {
  assert.throws(
    () => ejecutar([{ json: null }]),
    /objeto JSON válido/
  );
});

test('una propiedad obligatoria ausente provoca un error', () => {
  const entrada = { ...shipmentValido };
  delete entrada.estimado_us;

  assert.throws(
    () => ejecutar([{ json: entrada }]),
    /estructura esperada/
  );
});

test('una propiedad adicional provoca un error', () => {
  const entrada = {
    ...shipmentValido,
    campo_extra: true
  };

  assert.throws(
    () => ejecutar([{ json: entrada }]),
    /estructura esperada/
  );
});

test('shipment_id vacío provoca un error', () => {
  const entrada = {
    ...shipmentValido,
    shipment_id: ''
  };

  assert.throws(
    () => ejecutar([{ json: entrada }]),
    /shipment_id/
  );
});

test('los instantes deben ser cadenas decimales válidas', () => {
  for (const valor of ['01', '+1', '-0', '1.5', 10, null]) {
    const entrada = {
      ...shipmentValido,
      asignado_us: valor
    };

    assert.throws(
      () => ejecutar([{ json: entrada }]),
      /asignado_us/
    );
  }
});

test('una prioridad no admitida provoca un error', () => {
  const entrada = {
    ...shipmentValido,
    priority: 'urgent'
  };

  assert.throws(
    () => ejecutar([{ json: entrada }]),
    /priority/
  );
});
