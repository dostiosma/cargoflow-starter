const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const directorio = path.resolve(__dirname, '..');

function leerLineas(archivo) {
  return fs.readFileSync(archivo, 'utf8')
    .split('\n')
    .map(linea => linea.endsWith('\r') ? linea.slice(0, -1) : linea);
}

const lineasLogica = leerLineas(
  path.join(directorio, 'wf2-logic.js')
);

const lineasAdaptadores = leerLineas(
  path.join(directorio, 'wf2-n8n-adapters.js')
);

const bloquesEsperados = [
  { nombre: 'referencia', fragmento: 'referencia' },
  { nombre: 'validacion', fragmento: 'validacion' },
  { nombre: 'calculo', fragmento: 'calculo' },
  { nombre: 'clasificacion', fragmento: 'clasificacion' },
  { nombre: 'resumen', fragmento: 'clasificacion' }
];

function extraer(lineas, apertura, cierre) {
  const inicios = [];

  for (let i = 0; i < lineas.length; i++) {
    if (lineas[i] === apertura) inicios.push(i);
  }

  assert.equal(inicios.length, 1, `Marca inicial única: ${apertura}`);

  const inicio = inicios[0];
  const finales = [];

  for (let i = inicio + 1; i < lineas.length; i++) {
    if (lineas[i] === cierre) finales.push(i);
  }

  assert.equal(finales.length, 1, `Marca final única: ${cierre}`);
  assert.ok(finales[0] > inicio);

  return lineas.slice(inicio + 1, finales[0]).join('\n');
}

test('el archivo contiene exactamente los cinco bloques en orden', () => {
  const marcadoresEsperados = bloquesEsperados.flatMap(({ nombre }) => [
    `// ==== ADAPTADOR ${nombre} ====`,
    `// ==== FIN ADAPTADOR ${nombre} ====`
  ]);

  const marcadoresReales = lineasAdaptadores.filter(linea =>
    linea.startsWith('// ==== ADAPTADOR ') ||
    linea.startsWith('// ==== FIN ADAPTADOR ')
  );

  assert.deepEqual(marcadoresReales, marcadoresEsperados);

  let bloqueActivo = null;

  for (const linea of lineasAdaptadores) {
    const apertura = linea.match(/^\/\/ ==== ADAPTADOR ([a-z]+) ====$/);
    const cierre = linea.match(/^\/\/ ==== FIN ADAPTADOR ([a-z]+) ====$/);

    if (apertura) {
      assert.equal(bloqueActivo, null, 'No debe haber bloques anidados');
      bloqueActivo = apertura[1];
      continue;
    }

    if (cierre) {
      assert.equal(cierre[1], bloqueActivo);
      bloqueActivo = null;
      continue;
    }

    if (bloqueActivo === null &&
        linea.trim() !== '' &&
        !linea.trim().startsWith('//')) {
      assert.fail(`Código fuera de los bloques: ${linea}`);
    }
  }

  assert.equal(bloqueActivo, null);
});

for (const { nombre, fragmento: nombreFragmento } of bloquesEsperados) {
  test(`${nombre}: composición canónica con sintaxis JavaScript válida`, () => {
    const fragmento = extraer(
      lineasLogica,
      `// ==== FRAGMENTO ${nombreFragmento} ====`,
      `// ==== FIN FRAGMENTO ${nombreFragmento} ====`
    );

    const adaptador = extraer(
      lineasAdaptadores,
      `// ==== ADAPTADOR ${nombre} ====`,
      `// ==== FIN ADAPTADOR ${nombre} ====`
    );

    const composicion = fragmento + '\n\n' + adaptador;

    assert.ok(fragmento.length > 0);
    assert.ok(adaptador.length > 0);

    assert.doesNotThrow(() => {
      new vm.Script(`(function () {\n${composicion}\n})()`);
    });

    assert.equal(/\brequire\s*\(/.test(composicion), false);
    assert.equal(/^\s*import\s/m.test(composicion), false);
  });
}

test('los fragmentos no contienen APIs de entrada propias de n8n', () => {
  for (const { fragmento } of bloquesEsperados) {
    const codigo = extraer(
      lineasLogica,
      `// ==== FRAGMENTO ${fragmento} ====`,
      `// ==== FIN FRAGMENTO ${fragmento} ====`
    );

    assert.equal(/\$input|\$json|\$\(/.test(codigo), false);
  }
});

test('Date.now aparece solamente una vez en el fragmento referencia', () => {
  for (const { nombre, fragmento } of bloquesEsperados) {
    const codigo = extraer(
      lineasLogica,
      `// ==== FRAGMENTO ${fragmento} ====`,
      `// ==== FIN FRAGMENTO ${fragmento} ====`
    );

    const llamadas = codigo.match(/\bDate\.now\s*\(/g) || [];
    assert.equal(llamadas.length, nombre === 'referencia' ? 1 : 0);

    const adaptador = extraer(
      lineasAdaptadores,
      `// ==== ADAPTADOR ${nombre} ====`,
      `// ==== FIN ADAPTADOR ${nombre} ====`
    );

    assert.equal(/\bDate\.now\s*\(/.test(adaptador), false);
  }
});

test('los códigos compuestos no acceden a red, credenciales ni entorno', () => {
  const prohibidos = [
    [/\brequire\s*\(/, 'require'],
    [/^\s*import\s/m, 'import'],
    [/\b(?:fetch|axios)\s*\(/i, 'cliente HTTP'],
    [/\bXMLHttpRequest\b/, 'XMLHttpRequest'],
    [/\bprocess\.env\b|\$env\b|\$credentials\b/i, 'entorno o credenciales'],
    [/https?:\/\//i, 'URL literal'],
    [/\b(?:http|https)\.(?:request|get|post|patch)\s*\(/i, 'llamada HTTP directa'],
    [/\bsetTimeout\s*\(|\bsetInterval\s*\(/, 'temporizador'],
    [/\beval\s*\(/, 'eval'],
    [/\bN8N_API_KEY\b/i, 'secreto']
  ];

  for (const { nombre, fragmento: nombreFragmento } of bloquesEsperados) {
    const fragmento = extraer(
      lineasLogica,
      `// ==== FRAGMENTO ${nombreFragmento} ====`,
      `// ==== FIN FRAGMENTO ${nombreFragmento} ====`
    );

    const adaptador = extraer(
      lineasAdaptadores,
      `// ==== ADAPTADOR ${nombre} ====`,
      `// ==== FIN ADAPTADOR ${nombre} ====`
    );

    const composicion = fragmento + '\n\n' + adaptador;

    for (const [patron, descripcion] of prohibidos) {
      assert.equal(
        patron.test(composicion),
        false,
        `${nombre} contiene una capacidad no permitida: ${descripcion}`
      );
    }
  }
});
