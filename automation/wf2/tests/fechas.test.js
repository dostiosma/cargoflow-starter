'use strict';

// Gramatica de fechas de WF2 (spec, seccion 9: «Gramatica de fechas de WF2» y
// «Datos validos para el calculo de WF2»; seccion 14: «Gramatica de fechas» y
// «Microsegundos exactos»). La interpretacion de fechas es interna al
// fragmento `validacion`: se prueba a traves de `validar`, observando el
// instante convertido (`asignado_us`, `estimado_us`) o el motivo de omision.

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, leerDelContexto, llamar, envio, respuesta, crearPrng } = require('./harness');
const { instanteDeTexto } = require('./oraculo');
const { ACEPTADAS, RECHAZADAS, MINIMO_US, MAXIMO_US } = require('./casos-fechas');

const { funciones, contexto } = cargarFragmento('validacion');
const validar = (entrada) => llamar(funciones.validar, entrada);

const MINIMO_TEXTO = '0001-01-01T00:00:00Z';
const MAXIMO_TEXTO = '9999-12-31T23:59:59.999999Z';
// Con la referencia en el maximo, la condicion 3 nunca interfiere.
const REFERENCIA_MAXIMA = MAXIMO_US;

function evaluar(elemento, referencia) {
  const salida = validar({ referencia_us: referencia || REFERENCIA_MAXIMA, consulta: respuesta(200, [elemento]) });
  assert.equal(salida.recibidos, 1);
  assert.equal(salida.accion, 'continuar');
  assert.equal(salida.omitidos + salida.para_calcular.length, 1);
  return salida;
}

// `valor` como assigned_at, con un estimated_delivery valido en el maximo.
function comoAsignado(valor) {
  const salida = evaluar(envio(1, { assigned_at: valor, estimated_delivery: MAXIMO_TEXTO }));
  if (salida.para_calcular.length === 1) {
    return { interpretado: true, us: salida.para_calcular[0].asignado_us };
  }
  const motivo = salida.registros[0].motivo;
  // Con assigned_at en el maximo no cabe un estimated_delivery posterior: la
  // fecha se interpreto y la omision es la condicion 2.
  return { interpretado: motivo !== 'assigned_at_no_interpretable', motivo };
}

// `valor` como estimated_delivery, con un assigned_at valido en el minimo.
function comoEstimado(valor) {
  const salida = evaluar(envio(1, { assigned_at: MINIMO_TEXTO, estimated_delivery: valor }));
  if (salida.para_calcular.length === 1) {
    return { interpretado: true, us: salida.para_calcular[0].estimado_us };
  }
  const motivo = salida.registros[0].motivo;
  return { interpretado: motivo !== 'estimated_delivery_no_interpretable', motivo };
}

// ---------------------------------------------------------------------------
// Fechas aceptadas, con el instante literal calculado con Python
// ---------------------------------------------------------------------------

for (const [texto, esperadoUs] of ACEPTADAS) {
  test('acepta ' + texto + ' como assigned_at: ' + esperadoUs + ' us', () => {
    const resultado = comoAsignado(texto);
    assert.equal(resultado.interpretado, true);
    if (esperadoUs === MAXIMO_US) {
      assert.equal(resultado.motivo, 'estimated_delivery_no_posterior');
    } else {
      assert.equal(resultado.us, esperadoUs);
    }
  });

  test('acepta ' + texto + ' como estimated_delivery: ' + esperadoUs + ' us', () => {
    const resultado = comoEstimado(texto);
    assert.equal(resultado.interpretado, true);
    if (esperadoUs === MINIMO_US) {
      assert.equal(resultado.motivo, 'estimated_delivery_no_posterior');
    } else {
      assert.equal(resultado.us, esperadoUs);
    }
  });

  test('el oraculo interpreta ' + texto + ' igual que el literal de Python', () => {
    assert.equal(String(instanteDeTexto(texto)), esperadoUs);
  });
}

// ---------------------------------------------------------------------------
// Fechas rechazadas
// ---------------------------------------------------------------------------

for (const [descripcion, valor] of RECHAZADAS) {
  test('rechaza ' + descripcion + ' (' + JSON.stringify(valor) + ') como assigned_at', () => {
    const resultado = comoAsignado(valor);
    assert.equal(resultado.interpretado, false);
    assert.equal(resultado.motivo, 'assigned_at_no_interpretable');
  });

  test('rechaza ' + descripcion + ' (' + JSON.stringify(valor) + ') como estimated_delivery', () => {
    const resultado = comoEstimado(valor);
    assert.equal(resultado.interpretado, false);
    assert.equal(resultado.motivo, 'estimated_delivery_no_interpretable');
  });

  test('el oraculo tambien rechaza ' + descripcion, () => {
    assert.equal(instanteDeTexto(valor), null);
  });
}

// ---------------------------------------------------------------------------
// Equivalencias de la seccion 14
// ---------------------------------------------------------------------------

test('-05:00, +05:30 y la fecha sin designador dan el mismo instante que ...T15:00:00Z', () => {
  const referencia = comoAsignado('2026-01-15T15:00:00Z').us;
  assert.equal(referencia, '1768489200000000');
  for (const texto of ['2026-01-15T10:00:00-05:00', '2026-01-15T20:30:00+05:30', '2026-01-15T15:00:00']) {
    assert.equal(comoAsignado(texto).us, referencia, texto);
    assert.equal(comoEstimado(texto).us, referencia, texto);
  }
});

test('.1 y .100000 son el mismo instante y se completan con ceros a la derecha', () => {
  const base = comoAsignado('2026-01-15T15:00:00Z').us;
  assert.equal(BigInt(comoAsignado('2026-01-15T15:00:00.1Z').us) - BigInt(base), 100000n);
  assert.equal(comoAsignado('2026-01-15T15:00:00.1Z').us, comoAsignado('2026-01-15T15:00:00.100000Z').us);
  for (const [fraccion, micro] of [['1', 100000n], ['12', 120000n], ['123', 123000n], ['1234', 123400n],
    ['12345', 123450n], ['123456', 123456n], ['000001', 1n], ['0', 0n], ['999999', 999999n]]) {
    assert.equal(BigInt(comoAsignado('2026-01-15T15:00:00.' + fraccion + 'Z').us) - BigInt(base), micro, fraccion);
  }
});

test('un offset no cambia los microsegundos: solo desplaza los segundos', () => {
  const sin = BigInt(comoAsignado('2026-01-15T15:00:00.123456Z').us);
  const con = BigInt(comoAsignado('2026-01-15T20:30:00.123456+05:30').us);
  assert.equal(con, sin);
});

test('el instante de un texto no depende de new Date ni de la zona local del proceso', () => {
  // Resultado literal de Python; la matriz de zonas repite esta prueba en cuatro zonas.
  assert.equal(comoAsignado('2026-03-08T02:30:00').us, '1772937000000000'); // hueco de horario de verano en New York
  assert.equal(comoAsignado('2026-11-01T01:30:00').us, '1793496600000000'); // hora ambigua en New York
  assert.equal(comoAsignado('2026-01-15T15:00:00').us, comoAsignado('2026-01-15T15:00:00Z').us);
});

// ---------------------------------------------------------------------------
// Rango del instante UTC
// ---------------------------------------------------------------------------

test('el rango se comprueba tambien despues de convertir el offset a UTC', () => {
  assert.equal(comoAsignado('0001-01-01T00:00:00Z').us, MINIMO_US);
  assert.equal(comoAsignado('0001-01-01T01:00:00+01:00').us, MINIMO_US);
  assert.equal(comoAsignado('0001-01-01T00:00:00+01:00').interpretado, false);
  assert.equal(comoAsignado('9999-12-31T22:59:59.999999-01:00').motivo, 'estimated_delivery_no_posterior');
  assert.equal(comoAsignado('9999-12-31T23:59:59-01:00').interpretado, false);
  assert.equal(comoAsignado('9999-12-31T23:59:59.999999-00:01').interpretado, false);
  assert.equal(comoAsignado('0001-01-01T00:00:00.5+00:01').interpretado, false);
  assert.equal(comoAsignado('0001-01-01T00:00:00.000001+00:00').us, '-62135596799999999');
  // El ano escrito es valido (0001 y 9999) pero el instante UTC no.
  assert.equal(comoEstimado('9999-12-31T23:59:59.999999-00:01').interpretado, false);
});

test('el instante minimo y el maximo son los de Python datetime.min y datetime.max', () => {
  assert.equal(comoEstimado(MAXIMO_TEXTO).us, MAXIMO_US);
  assert.equal(comoAsignado(MINIMO_TEXTO).us, MINIMO_US);
  assert.equal(MINIMO_US, '-62135596800000000');
  assert.equal(MAXIMO_US, '253402300799999999');
});

// ---------------------------------------------------------------------------
// Cadenas decimales de instantes
// ---------------------------------------------------------------------------

test('los instantes viajan como cadenas decimales: negativos con -, sin + ni ceros a la izquierda, "0" para el epoch', () => {
  assert.equal(comoAsignado('1970-01-01T00:00:00Z').us, '0');
  assert.equal(comoAsignado('1969-12-31T23:59:59.999999Z').us, '-1');
  assert.equal(comoAsignado('1969-12-31T23:59:59.5Z').us, '-500000');
  for (const [texto] of ACEPTADAS) {
    const resultado = comoAsignado(texto);
    if (resultado.us !== undefined) {
      assert.match(resultado.us, /^(0|-?[1-9][0-9]*)$/, texto);
    }
  }
  // Mayor que 2^53 - 1: no se representa sin perdida como numero de JavaScript.
  const grande = comoEstimado(MAXIMO_TEXTO).us;
  assert.ok(BigInt(grande) > BigInt(Number.MAX_SAFE_INTEGER));
  assert.equal(grande, '253402300799999999');
});

// ---------------------------------------------------------------------------
// Microsegundos exactos en las condiciones 2 y 3
// ---------------------------------------------------------------------------

test('condicion 3: un microsegundo decide si assigned_at es posterior a la referencia', () => {
  const referencia = '1768489200000000'; // 2026-01-15T15:00:00Z
  const estimado = '2026-01-15T19:00:00Z';
  const conAsignado = (texto) => evaluar(envio(1, { assigned_at: texto, estimated_delivery: estimado }), referencia);
  const igual = conAsignado('2026-01-15T15:00:00Z');
  assert.equal(igual.para_calcular.length, 1, 'igual a la referencia: valido');
  const antes = conAsignado('2026-01-15T14:59:59.999999Z');
  assert.equal(antes.para_calcular.length, 1, 'un microsegundo antes: valido');
  const despues = conAsignado('2026-01-15T15:00:00.000001Z');
  assert.equal(despues.para_calcular.length, 0, 'un microsegundo despues: omitido');
  assert.equal(despues.registros[0].motivo, 'assigned_at_posterior_a_la_referencia');
  // Con una referencia que no es multiplo de 1000 us (el microsegundo no se trunca a ms).
  const ref2 = '1768489200000500';
  assert.equal(evaluar(envio(1, { assigned_at: '2026-01-15T15:00:00.0005Z', estimated_delivery: estimado }), ref2)
    .para_calcular.length, 1);
  assert.equal(evaluar(envio(1, { assigned_at: '2026-01-15T15:00:00.000501Z', estimated_delivery: estimado }), ref2)
    .registros[0].motivo, 'assigned_at_posterior_a_la_referencia');
});

test('condicion 2: estimated_delivery un microsegundo posterior es valido; igual o anterior, no', () => {
  const asignado = '2026-01-15T12:00:00Z';
  const conEstimado = (texto) => evaluar(envio(1, { assigned_at: asignado, estimated_delivery: texto }), '1768489200000000');
  assert.equal(conEstimado('2026-01-15T12:00:00.000001Z').para_calcular.length, 1);
  assert.equal(conEstimado('2026-01-15T12:00:00Z').registros[0].motivo, 'estimated_delivery_no_posterior');
  assert.equal(conEstimado('2026-01-15T11:59:59.999999Z').registros[0].motivo, 'estimated_delivery_no_posterior');
  // Mismo instante expresado con otro offset: igual, no posterior.
  assert.equal(conEstimado('2026-01-15T07:00:00-05:00').registros[0].motivo, 'estimated_delivery_no_posterior');
  // Mismo instante con fracciones equivalentes.
  const iguales = evaluar(envio(1, { assigned_at: '2026-01-15T12:00:00.1Z', estimated_delivery: '2026-01-15T12:00:00.100000Z' }),
    '1768489200000000');
  assert.equal(iguales.registros[0].motivo, 'estimated_delivery_no_posterior');
});

test('ningun valor se trunca a milisegundos en el resultado de la validacion', () => {
  const salida = evaluar(envio(1, { assigned_at: '2026-01-15T12:00:00.123456Z', estimated_delivery: '2026-01-15T16:00:00.654321Z' }),
    '1768489200000000');
  assert.equal(salida.para_calcular[0].asignado_us, '1768478400123456');
  assert.equal(salida.para_calcular[0].estimado_us, '1768492800654321');
});

// ---------------------------------------------------------------------------
// Contraste con el oraculo: fechas generadas y mutadas
// ---------------------------------------------------------------------------

function dosDigitos(n) {
  return String(n).padStart(2, '0');
}

// Texto con la forma de la gramatica pero con numeros que pueden estar fuera
// de rango (mes 13, hora 24, dia 31 de abril, offset 24:00...).
function textoAleatorio(prng) {
  const anio = prng.elegir([prng.entero(1, 9999), prng.entero(1, 9999), 1, 9999, 2000, 1900, 2024, 2100, 0]);
  const mes = prng.entero(0, 13);
  const dia = prng.entero(0, 32);
  let texto = String(anio).padStart(4, '0') + '-' + dosDigitos(mes) + '-' + dosDigitos(dia) + 'T' +
    dosDigitos(prng.entero(0, 24)) + ':' + dosDigitos(prng.entero(0, 60)) + ':' + dosDigitos(prng.entero(0, 60));
  if (prng.entero(0, 1) === 1) {
    texto += '.' + String(prng.entero(0, 9999999)).padStart(prng.entero(1, 7), '0');
  }
  const zona = prng.entero(0, 3);
  if (zona === 1) {
    texto += 'Z';
  } else if (zona === 2) {
    texto += (prng.entero(0, 1) === 1 ? '+' : '-') + dosDigitos(prng.entero(0, 24)) + ':' + dosDigitos(prng.entero(0, 60));
  }
  return texto;
}

function mutar(prng, texto) {
  const alfabeto = ['0', '9', 'T', 'Z', 'z', 't', ' ', '-', '+', ':', '.', 'a', '\n', '1', '5'];
  const posicion = prng.entero(0, Math.max(0, texto.length - 1));
  switch (prng.entero(0, 4)) {
    case 0: return texto.slice(0, posicion) + prng.elegir(alfabeto) + texto.slice(posicion + 1);
    case 1: return texto.slice(0, posicion) + texto.slice(posicion + 1);
    case 2: return texto.slice(0, posicion) + prng.elegir(alfabeto) + texto.slice(posicion);
    case 3: return texto.slice(0, posicion);
    default: return texto + prng.elegir(alfabeto);
  }
}

test('4000 fechas generadas y mutadas se interpretan igual que el oraculo independiente', () => {
  const prng = crearPrng(2026121901);
  let aceptadas = 0;
  let rechazadas = 0;
  for (let i = 0; i < 4000; i++) {
    let texto = textoAleatorio(prng);
    if (i % 2 === 1) {
      texto = mutar(prng, texto);
    }
    const esperado = instanteDeTexto(texto);
    const real = comoAsignado(texto);
    if (esperado === null) {
      rechazadas += 1;
      assert.equal(real.interpretado, false, JSON.stringify(texto));
      assert.equal(real.motivo, 'assigned_at_no_interpretable', JSON.stringify(texto));
    } else {
      aceptadas += 1;
      assert.equal(real.interpretado, true, JSON.stringify(texto));
      if (esperado === BigInt(MAXIMO_US)) {
        assert.equal(real.motivo, 'estimated_delivery_no_posterior');
      } else {
        assert.equal(real.us, esperado.toString(), JSON.stringify(texto));
      }
    }
  }
  // El generador produce ambos resultados en cantidad suficiente para que la comparacion tenga sentido.
  assert.ok(aceptadas > 300, 'aceptadas: ' + aceptadas);
  assert.ok(rechazadas > 300, 'rechazadas: ' + rechazadas);
});

test('la interpretacion de fechas no usa Date', () => {
  assert.deepEqual(leerDelContexto(contexto, 'globalThis.__usosDeDate'), []);
});
