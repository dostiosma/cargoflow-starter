'use strict';

// Estructura de automation/wf2/wf2-logic.js y aislamiento de los fragmentos
// (spec, seccion 9: «Contrato de datos de los fragmentos de WF2», «Archivo
// canonico»; seccion 14: «Reloj controlado» y «Reloj inyectado»).

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');

const {
  NOMBRES_FRAGMENTOS,
  FUNCIONES_DE_ENTRADA,
  leerLogica,
  marcaApertura,
  marcaCierre,
  extraerFragmentos,
  cargarFragmento,
  leerDelContexto,
  llamar,
  envio,
  respuesta,
  REFERENCIA_US
} = require('./harness');

// Quita comentarios de linea y de bloque respetando las cadenas de texto. Los
// fragmentos no contienen // ni /* dentro de cadenas ni de expresiones
// regulares.
function sinComentarios(texto) {
  let salida = '';
  let i = 0;
  let comilla = null;
  while (i < texto.length) {
    const c = texto[i];
    const siguiente = texto[i + 1];
    if (comilla !== null) {
      salida += c;
      if (c === '\\') {
        salida += siguiente === undefined ? '' : siguiente;
        i += 2;
        continue;
      }
      if (c === comilla) {
        comilla = null;
      }
      i += 1;
    } else if (c === "'" || c === '"' || c === '`') {
      comilla = c;
      salida += c;
      i += 1;
    } else if (c === '/' && siguiente === '/') {
      while (i < texto.length && texto[i] !== '\n') {
        i += 1;
      }
    } else if (c === '/' && siguiente === '*') {
      i += 2;
      while (i < texto.length && !(texto[i] === '*' && texto[i + 1] === '/')) {
        i += 1;
      }
      i += 2;
    } else {
      salida += c;
      i += 1;
    }
  }
  return salida;
}

const lineasDelArchivo = leerLogica().split('\n').map((linea) => linea.replace(/\r$/, ''));
const fragmentos = extraerFragmentos(leerLogica());

test('el archivo declara exactamente cuatro fragmentos, con sus marcas, en el orden del contrato', () => {
  const aperturas = lineasDelArchivo.filter((l) => /^\/\/ ==== FRAGMENTO \S+ ====$/.test(l));
  const cierres = lineasDelArchivo.filter((l) => /^\/\/ ==== FIN FRAGMENTO \S+ ====$/.test(l));
  assert.deepEqual(aperturas, NOMBRES_FRAGMENTOS.map(marcaApertura));
  assert.deepEqual(cierres, NOMBRES_FRAGMENTOS.map(marcaCierre));
  assert.deepEqual(Object.keys(fragmentos), NOMBRES_FRAGMENTOS);
  assert.deepEqual([...NOMBRES_FRAGMENTOS].sort(), ['calculo', 'clasificacion', 'referencia', 'validacion']);
});

test('ninguna otra linea del archivo parece una marca de fragmento', () => {
  const sospechosas = lineasDelArchivo.filter((l) => /FRAGMENTO|====/.test(l) &&
    !NOMBRES_FRAGMENTOS.some((n) => l === marcaApertura(n) || l === marcaCierre(n)));
  assert.deepEqual(sospechosas, []);
});

test('la apertura de cada fragmento precede a su cierre y los fragmentos no se anidan ni se solapan', () => {
  let ultimo = -1;
  for (const nombre of NOMBRES_FRAGMENTOS) {
    const abre = lineasDelArchivo.indexOf(marcaApertura(nombre));
    const cierra = lineasDelArchivo.indexOf(marcaCierre(nombre));
    assert.ok(abre > ultimo, nombre + ': empieza antes de terminar el anterior');
    assert.ok(cierra > abre, nombre + ': cierra antes de abrir');
    ultimo = cierra;
  }
});

test('fuera de los fragmentos solo hay comentarios y lineas en blanco', () => {
  let dentro = false;
  const fuera = [];
  for (const linea of lineasDelArchivo) {
    if (NOMBRES_FRAGMENTOS.some((n) => linea === marcaApertura(n))) {
      dentro = true;
    } else if (NOMBRES_FRAGMENTOS.some((n) => linea === marcaCierre(n))) {
      dentro = false;
    } else if (!dentro) {
      fuera.push(linea);
    }
  }
  const codigo = fuera.filter((l) => l.trim() !== '' && !l.trim().startsWith('//'));
  assert.deepEqual(codigo, []);
});

test('el texto de cada fragmento es el comprendido entre las marcas, sin incluirlas', () => {
  for (const nombre of NOMBRES_FRAGMENTOS) {
    const abre = lineasDelArchivo.indexOf(marcaApertura(nombre));
    const cierra = lineasDelArchivo.indexOf(marcaCierre(nombre));
    assert.equal(fragmentos[nombre], lineasDelArchivo.slice(abre + 1, cierra).join('\n'));
    assert.ok(fragmentos[nombre].trim().length > 0, nombre + ' esta vacio');
    assert.ok(!fragmentos[nombre].includes('FRAGMENTO'), nombre + ' incluye una marca');
  }
});

test('el extractor rechaza estructuras que incumplen el contrato de las marcas', () => {
  const a = marcaApertura('referencia');
  const c = marcaCierre('referencia');
  assert.throws(() => extraerFragmentos([a, a, c].join('\n')), /anidado/);
  assert.throws(() => extraerFragmentos([a, 'x', c, a, 'y', c].join('\n')), /repetido/);
  assert.throws(() => extraerFragmentos([a, 'x'].join('\n')), /sin cerrar/);
  assert.throws(() => extraerFragmentos([c].join('\n')), /cierre inesperado/);
  assert.throws(() => extraerFragmentos([a, marcaCierre('calculo')].join('\n')), /cierre inesperado/);
  assert.deepEqual(extraerFragmentos(['// previo', a, 'x', 'y', c, '// posterior'].join('\n')),
    { referencia: 'x\ny' });
});

for (const nombre of NOMBRES_FRAGMENTOS) {
  const codigo = sinComentarios(fragmentos[nombre]);
  const otras = NOMBRES_FRAGMENTOS.flatMap((otro) => (otro === nombre ? [] : FUNCIONES_DE_ENTRADA[otro]));

  test(nombre + ': no contiene import, require ni ninguna API de n8n', () => {
    assert.ok(!/\bimport\b/.test(codigo), 'contiene import');
    assert.ok(!/\brequire\b/.test(codigo), 'contiene require');
    assert.ok(!/\bmodule\b|\bexports\b|\bprocess\b|\bglobalThis\b|\bconsole\b/.test(codigo),
      'usa module, exports, process, globalThis o console');
    assert.ok(!/\$input|\$json|\$node|\$items|\$\(|\$workflow|\$execution|\$env|\$prevNode|\$item\b/.test(codigo),
      'usa una API de n8n');
    assert.ok(!/\bn8n\b/i.test(codigo), 'menciona n8n en el codigo');
  });

  test(nombre + ': no contiene un return de nivel superior y compila como script', () => {
    assert.ok(!/^return\b/m.test(codigo), 'return sin sangria');
    assert.doesNotThrow(() => new vm.Script(fragmentos[nombre]));
    // La comprobacion detecta un return de nivel superior si existiera.
    assert.throws(() => new vm.Script(fragmentos[nombre] + '\nreturn 1;'), SyntaxError);
  });

  test(nombre + ': no hace referencia a otro fragmento', () => {
    for (const funcion of otras) {
      assert.ok(!new RegExp('\\b' + funcion + '\\s*\\(').test(codigo),
        'llama a ' + funcion + ', que es de otro fragmento');
    }
    assert.ok(!/FRAGMENTO/.test(fragmentos[nombre]));
  });

  test(nombre + ': declara solo las funciones de entrada que le corresponden y no las de otros', () => {
    const { contexto, funciones } = cargarFragmento(nombre);
    assert.deepEqual(Object.keys(funciones), FUNCIONES_DE_ENTRADA[nombre]);
    for (const funcion of otras) {
      assert.equal(vm.runInContext('typeof ' + funcion, contexto), 'undefined',
        funcion + ' existe en el contexto de ' + nombre);
    }
  });

  test(nombre + ': se evalua en un contexto aislado, sin require, process, module ni API de n8n', () => {
    const { contexto } = cargarFragmento(nombre);
    for (const global of ['require', 'process', 'module', 'exports', 'Buffer', 'setTimeout', '$input', '$json', '$']) {
      assert.equal(vm.runInContext('typeof ' + global, contexto), 'undefined', global + ' esta definido');
    }
  });
}

test('dos evaluaciones del mismo fragmento no comparten estado', () => {
  const uno = cargarFragmento('calculo');
  const dos = cargarFragmento('calculo');
  assert.notEqual(uno.contexto, dos.contexto);
  assert.notEqual(uno.funciones.calcular, dos.funciones.calcular);
  vm.runInContext('globalThis.marca = 1', uno.contexto);
  assert.equal(vm.runInContext('typeof marca', dos.contexto), 'undefined');
});

test('Date.now() aparece una sola vez en todo el archivo, en el fragmento referencia', () => {
  const codigoReferencia = sinComentarios(fragmentos.referencia);
  assert.equal((codigoReferencia.match(/Date\.now\(\)/g) || []).length, 1);
  assert.ok(codigoReferencia.includes('BigInt(Date.now()) * 1000n'), 'conversion con BigInt(Date.now()) * 1000n');
  assert.ok(!/Date\.now\(\)\s*\*/.test(codigoReferencia), 'multiplica Date.now() en Number');
  assert.ok(!/new\s+Date|Date\.parse|Date\.UTC|\bDate\s*\(/.test(codigoReferencia));
  for (const nombre of ['validacion', 'calculo', 'clasificacion']) {
    assert.ok(!/\bDate\b/.test(sinComentarios(fragmentos[nombre])),
      nombre + ' menciona Date');
  }
  // El archivo completo: Date.now() solo en codigo de referencia.
  const todoElCodigo = sinComentarios(leerLogica());
  assert.equal((todoElCodigo.match(/Date\.now\(\)/g) || []).length, 1);
  assert.equal((todoElCodigo.match(/\bDate\b/g) || []).length, 1);
});

test('la logica pura no usa Date en ninguna funcion (Date prohibido y vigilado en su contexto)', () => {
  const validacion = cargarFragmento('validacion');
  const calculo = cargarFragmento('calculo');
  const clasificacion = cargarFragmento('clasificacion');

  const lista = [envio(1), envio(2, { priority: 'critical' }), envio(3, { assigned_at: 'no es fecha' })];
  const validada = llamar(validacion.funciones.validar,
    { referencia_us: REFERENCIA_US, consulta: respuesta(200, lista) });
  assert.equal(validada.para_calcular.length, 2);
  const calculada = validada.para_calcular.map((s) => llamar(calculo.funciones.calcular, s));
  const clasificada = llamar(clasificacion.funciones.clasificar, {
    shipment_id: calculada[0].shipment_id,
    delay_risk_score_enviado: calculada[0].delay_risk_score,
    llamada: respuesta(200, { id: calculada[0].shipment_id, delay_risk_score: calculada[0].delay_risk_score })
  });
  llamar(clasificacion.funciones.resumir, { recibidos: 3, omitidos: 1, resultados: [clasificada, clasificada] });

  for (const { contexto } of [validacion, calculo, clasificacion]) {
    assert.deepEqual(leerDelContexto(contexto, 'globalThis.__usosDeDate'), []);
  }
});
