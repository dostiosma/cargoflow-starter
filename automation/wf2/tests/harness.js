'use strict';

// Harness de las pruebas de logica aislada de WF2 (spec, seccion 9 «Fase F2b»
// y seccion 14). Extrae el texto de cada fragmento de ../wf2-logic.js entre sus
// marcas y lo evalua con node:vm en un contexto propio y aislado. No contiene
// ninguna copia de la logica de WF2 y no importa el oraculo.

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const RUTA_LOGICA = path.join(__dirname, '..', 'wf2-logic.js');

const NOMBRES_FRAGMENTOS = ['referencia', 'validacion', 'calculo', 'clasificacion'];

// Funciones de entrada que debe declarar cada fragmento (spec, seccion 9).
const FUNCIONES_DE_ENTRADA = {
  referencia: ['referencia'],
  validacion: ['validar'],
  calculo: ['calcular'],
  clasificacion: ['clasificar', 'resumir']
};

function leerLogica() {
  return fs.readFileSync(RUTA_LOGICA, 'utf8');
}

function marcaApertura(nombre) {
  return '// ==== FRAGMENTO ' + nombre + ' ====';
}

function marcaCierre(nombre) {
  return '// ==== FIN FRAGMENTO ' + nombre + ' ====';
}

// Devuelve { nombre: textoDelFragmento }. El texto es el comprendido entre las
// dos lineas de marca, sin incluirlas. Lanza un Error si la estructura no es
// exactamente la del contrato.
function extraerFragmentos(texto) {
  const lineas = texto.split('\n').map((linea) => linea.replace(/\r$/, ''));
  const fragmentos = {};
  let abierto = null;
  let acumulado = [];
  for (let i = 0; i < lineas.length; i++) {
    const linea = lineas[i];
    let coincidio = false;
    for (const nombre of NOMBRES_FRAGMENTOS) {
      if (linea === marcaApertura(nombre)) {
        if (abierto !== null) {
          throw new Error('fragmento anidado: ' + nombre + ' dentro de ' + abierto);
        }
        if (Object.prototype.hasOwnProperty.call(fragmentos, nombre)) {
          throw new Error('fragmento repetido: ' + nombre);
        }
        abierto = nombre;
        acumulado = [];
        coincidio = true;
      } else if (linea === marcaCierre(nombre)) {
        if (abierto !== nombre) {
          throw new Error('cierre inesperado de ' + nombre + ' (abierto: ' + abierto + ')');
        }
        fragmentos[nombre] = acumulado.join('\n');
        abierto = null;
        coincidio = true;
      }
    }
    if (!coincidio && abierto !== null) {
      acumulado.push(linea);
    }
  }
  if (abierto !== null) {
    throw new Error('fragmento sin cerrar: ' + abierto);
  }
  return fragmentos;
}

// ---------------------------------------------------------------------------
// Contextos aislados
// ---------------------------------------------------------------------------

// Sustituye Date en el contexto por una funcion que registra y rechaza todo
// uso. Con ella, cualquier lectura del reloj o analisis de fechas con Date en
// la logica pura hace fallar la prueba y queda registrado en __usosDeDate.
const CODIGO_DATE_PROHIBIDO = [
  'globalThis.__usosDeDate = [];',
  '(function () {',
  '  function Prohibido() {',
  "    globalThis.__usosDeDate.push('Date()');",
  "    throw new Error('uso prohibido de Date');",
  '  }',
  "  ['now', 'parse', 'UTC'].forEach(function (nombre) {",
  '    Prohibido[nombre] = function () {',
  "      globalThis.__usosDeDate.push('Date.' + nombre);",
  "      throw new Error('uso prohibido de Date.' + nombre);",
  '    };',
  '  });',
  '  globalThis.Date = Prohibido;',
  '})();'
].join('\n');

// Igual que la anterior, pero Date.now es un espia que devuelve los valores
// controlados (uno por llamada; el ultimo se repite). Solo Date.now esta
// permitido: cualquier otro uso de Date queda registrado y lanza un error.
function codigoRelojControlado(valores) {
  return [
    CODIGO_DATE_PROHIBIDO,
    'globalThis.__valoresDelReloj = ' + JSON.stringify(valores) + ';',
    'globalThis.__llamadasANow = 0;',
    'Date.now = function () {',
    '  const indice = Math.min(globalThis.__llamadasANow, globalThis.__valoresDelReloj.length - 1);',
    '  globalThis.__llamadasANow += 1;',
    '  return globalThis.__valoresDelReloj[indice];',
    '};'
  ].join('\n');
}

// Carga un fragmento en un contexto nuevo. Con opciones.reloj (lista de
// milisegundos) Date.now es un espia; sin ella, Date esta prohibido.
function cargarFragmento(nombre, opciones) {
  const reloj = opciones && opciones.reloj;
  const fragmentos = extraerFragmentos(leerLogica());
  assert.ok(Object.prototype.hasOwnProperty.call(fragmentos, nombre), 'falta el fragmento ' + nombre);
  const contexto = vm.createContext({});
  vm.runInContext(reloj === undefined ? CODIGO_DATE_PROHIBIDO : codigoRelojControlado(reloj), contexto);
  vm.runInContext(fragmentos[nombre], contexto, { filename: 'wf2-logic.js#' + nombre });
  const funciones = {};
  for (const funcion of FUNCIONES_DE_ENTRADA[nombre]) {
    funciones[funcion] = vm.runInContext(funcion, contexto);
    assert.equal(typeof funciones[funcion], 'function', funcion + ' no es una funcion');
  }
  return { contexto, funciones, texto: fragmentos[nombre] };
}

// Lee un valor JSON del contexto (usos de Date registrados, llamadas a now).
function leerDelContexto(contexto, expresion) {
  return JSON.parse(vm.runInContext('JSON.stringify(' + expresion + ')', contexto));
}

// ---------------------------------------------------------------------------
// JSON puro, igualdad estructural e inmutabilidad (validos entre realms)
// ---------------------------------------------------------------------------

function aJson(valor) {
  return JSON.parse(JSON.stringify(valor));
}

function esObjetoPlano(valor) {
  if (valor === null || typeof valor !== 'object') {
    return false;
  }
  if (Object.prototype.toString.call(valor) !== '[object Object]') {
    return false;
  }
  const prototipo = Object.getPrototypeOf(valor);
  return prototipo === null || Object.getPrototypeOf(prototipo) === null;
}

// Devuelve null si el valor es JSON puro (objetos planos, listas, textos,
// numeros finitos, booleanos y null) o un texto con el primer problema.
function problemaDeJsonPuro(valor, ruta, vistos) {
  ruta = ruta || '$';
  vistos = vistos || new Set();
  if (valor === null) {
    return null;
  }
  const tipo = typeof valor;
  if (tipo === 'string' || tipo === 'boolean') {
    return null;
  }
  if (tipo === 'number') {
    return Number.isFinite(valor) ? null : ruta + ': numero no finito (' + String(valor) + ')';
  }
  if (tipo !== 'object') {
    return ruta + ': tipo no JSON (' + tipo + ')';
  }
  if (vistos.has(valor)) {
    return ruta + ': referencia circular';
  }
  vistos.add(valor);
  try {
    if (Array.isArray(valor)) {
      if (Object.keys(valor).length !== valor.length) {
        return ruta + ': lista con huecos o propiedades extra';
      }
      for (let i = 0; i < valor.length; i++) {
        const problema = problemaDeJsonPuro(valor[i], ruta + '[' + i + ']', vistos);
        if (problema !== null) {
          return problema;
        }
      }
      return null;
    }
    if (!esObjetoPlano(valor)) {
      return ruta + ': objeto no plano (' + Object.prototype.toString.call(valor) + ')';
    }
    if (Object.getOwnPropertySymbols(valor).length > 0) {
      return ruta + ': propiedades de tipo Symbol';
    }
    for (const clave of Object.keys(valor)) {
      const descriptor = Object.getOwnPropertyDescriptor(valor, clave);
      if (!Object.prototype.hasOwnProperty.call(descriptor, 'value')) {
        return ruta + '.' + clave + ': propiedad con getter o setter';
      }
      const problema = problemaDeJsonPuro(descriptor.value, ruta + '.' + clave, vistos);
      if (problema !== null) {
        return problema;
      }
    }
    return null;
  } finally {
    vistos.delete(valor);
  }
}

// Igualdad estructural entre dos valores JSON que pueden venir de realms
// distintos (no compara prototipos).
function igualEstructural(a, b) {
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') {
    return Object.is(a, b);
  }
  if (Array.isArray(a) !== Array.isArray(b)) {
    return false;
  }
  if (Array.isArray(a)) {
    return a.length === b.length && a.every((elemento, i) => igualEstructural(elemento, b[i]));
  }
  const clavesA = Object.keys(a);
  const clavesB = Object.keys(b);
  return clavesA.length === clavesB.length &&
    clavesA.every((clave) => Object.prototype.hasOwnProperty.call(b, clave) &&
      igualEstructural(a[clave], b[clave]));
}

// Envuelve un valor JSON en proxies que registran cualquier intento de
// modificarlo (asignar, definir, borrar, cambiar el prototipo). El objeto
// original no se modifica nunca, ni siquiera ante esos intentos.
function espiarEntrada(valor) {
  const violaciones = [];
  function envolver(v, ruta) {
    if (v === null || typeof v !== 'object') {
      return v;
    }
    return new Proxy(v, {
      get(objetivo, clave, receptor) {
        const resultado = Reflect.get(objetivo, clave, receptor);
        return typeof clave === 'symbol' ? resultado : envolver(resultado, ruta + '.' + String(clave));
      },
      set(objetivo, clave) {
        violaciones.push('set ' + ruta + '.' + String(clave));
        return true;
      },
      defineProperty(objetivo, clave) {
        violaciones.push('defineProperty ' + ruta + '.' + String(clave));
        return true;
      },
      deleteProperty(objetivo, clave) {
        violaciones.push('deleteProperty ' + ruta + '.' + String(clave));
        return true;
      },
      setPrototypeOf() {
        violaciones.push('setPrototypeOf ' + ruta);
        return true;
      },
      preventExtensions() {
        violaciones.push('preventExtensions ' + ruta);
        return false;
      }
    });
  }
  return { proxy: envolver(valor, '$'), violaciones };
}

// Llama a una funcion del contexto con la entrada indicada y comprueba, en
// cada llamada: que no lanza, que no modifica su entrada (ni por proxy ni por
// comparacion con una instantanea) y que la salida es JSON puro y
// JSON.parse(JSON.stringify(salida)) es igual a la salida. Devuelve una copia
// JSON de la salida, comparable con assert.deepStrictEqual.
function llamar(funcion, entrada) {
  const antes = entrada === undefined ? undefined : JSON.stringify(entrada);
  const { proxy, violaciones } = espiarEntrada(entrada);
  const salida = funcion(proxy);
  assert.deepEqual(violaciones, [], 'la funcion intento modificar su entrada');
  assert.equal(entrada === undefined ? undefined : JSON.stringify(entrada), antes,
    'la entrada cambio tras la llamada');
  const problema = problemaDeJsonPuro(salida);
  assert.equal(problema, null, 'la salida no es JSON puro: ' + problema);
  const copia = aJson(salida);
  assert.ok(igualEstructural(copia, salida), 'JSON.parse(JSON.stringify(salida)) no es igual a la salida');
  return copia;
}

// ---------------------------------------------------------------------------
// Constructores de datos de prueba
// ---------------------------------------------------------------------------

// Instante de referencia fijo de las pruebas: 2026-01-15T15:00:00Z.
const REFERENCIA_US = '1768489200000000';

const HORA_US = 3600000000n;

// UUID de prueba determinista a partir de un numero.
function uuid(n) {
  return '00000000-0000-4000-8000-' + n.toString(16).padStart(12, '0');
}

// Elemento de la lista de la API con datos validos (asignado 3 h antes de la
// referencia, ETA a las 4 h) mas propiedades que WF2 no debe copiar.
function envio(n, cambios) {
  return Object.assign({
    id: uuid(n),
    assigned_at: '2026-01-15T12:00:00Z',
    estimated_delivery: '2026-01-15T16:00:00Z',
    priority: 'normal',
    status: 'in_transit',
    order_id: 'ORD-' + n,
    delay_risk_score: null
  }, cambios || {});
}

function respuesta(codigoHttp, cuerpo) {
  return { tipo: 'respuesta', codigo_http: codigoHttp, cuerpo: cuerpo };
}

function fallo(tipoDeFallo) {
  return { tipo: 'fallo', fallo: tipoDeFallo };
}

// PRNG determinista (mulberry32) para las pruebas con datos aleatorios: la
// semilla fija hace que el resultado sea identico en cualquier zona.
function crearPrng(semilla) {
  let estado = semilla >>> 0;
  function siguiente() {
    estado = (estado + 0x6D2B79F5) >>> 0;
    let t = estado;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
  return {
    siguiente,
    entero(minimo, maximo) {
      return minimo + Math.floor(siguiente() * (maximo - minimo + 1));
    },
    elegir(lista) {
      return lista[Math.floor(siguiente() * lista.length)];
    }
  };
}

module.exports = {
  RUTA_LOGICA,
  NOMBRES_FRAGMENTOS,
  FUNCIONES_DE_ENTRADA,
  REFERENCIA_US,
  HORA_US,
  leerLogica,
  marcaApertura,
  marcaCierre,
  extraerFragmentos,
  cargarFragmento,
  leerDelContexto,
  aJson,
  problemaDeJsonPuro,
  igualEstructural,
  espiarEntrada,
  llamar,
  uuid,
  envio,
  respuesta,
  fallo,
  crearPrng
};
