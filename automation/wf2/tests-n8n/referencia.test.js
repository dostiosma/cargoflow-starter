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
    .map((linea, indice) => linea === apertura ? indice : -1)
    .filter(indice => indice !== -1);

  const finales = lineas
    .map((linea, indice) => linea === cierre ? indice : -1)
    .filter(indice => indice !== -1);

  assert.equal(inicios.length, 1, `Marca de apertura inválida: ${apertura}`);
  assert.equal(finales.length, 1, `Marca de cierre inválida: ${cierre}`);
  assert.ok(finales[0] > inicios[0], `Orden inválido: ${apertura}`);

  return lineas.slice(inicios[0] + 1, finales[0]).join('\n');
}

test('referencia captura una vez el reloj y devuelve un único ítem', () => {
  const fragmento = extraerBloque(
    path.join(ROOT, 'automation/wf2/wf2-logic.js'),
    '// ==== FRAGMENTO referencia ====',
    '// ==== FIN FRAGMENTO referencia ===='
  );

  const adaptador = extraerBloque(
    path.join(ROOT, 'automation/wf2/wf2-n8n-adapters.js'),
    '// ==== ADAPTADOR referencia ====',
    '// ==== FIN ADAPTADOR referencia ===='
  );

  const codigo = `${fragmento}\n\n${adaptador}`;
  const programa = new vm.Script(
    `(function () {\n${codigo}\n})()`
  );

  const instanteFijo = 1797638400123;
  let llamadasAlReloj = 0;

  const resultado = programa.runInNewContext({
    Date: {
      now() {
        llamadasAlReloj++;
        return instanteFijo;
      }
    }
  });

  assert.equal(llamadasAlReloj, 1);
  assert.ok(Array.isArray(resultado));
  assert.equal(resultado.length, 1);

  assert.deepEqual(
    JSON.parse(JSON.stringify(resultado)),
    [{ json: { referencia_us: '1797638400123000' } }]
  );
});
