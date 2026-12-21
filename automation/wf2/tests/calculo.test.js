'use strict';

// Fragmento `calculo` (spec, seccion 6: «Calculo exacto»; seccion 9:
// «Fragmento `calculo`»; seccion 14: tabla de scores, «Tiempo estimado
// derivado», «Microsegundos exactos» y «Normalizacion»).

const test = require('node:test');
const assert = require('node:assert/strict');

const { cargarFragmento, leerDelContexto, llamar, HORA_US, uuid, crearPrng } = require('./harness');
const { puntuacionEsperada, textoDelScore } = require('./oraculo');

const { funciones, contexto } = cargarFragmento('calculo');
const calcular = (entrada) => llamar(funciones.calcular, entrada);

const BASE_US = 1768478400000000n; // 2026-01-15T12:00:00Z

// Shipment valido con transcurrido E y estimado T en microsegundos.
function shipment({ base = BASE_US, E, T, priority = 'normal', id = uuid(1) }) {
  return {
    shipment_id: id,
    asignado_us: base.toString(),
    estimado_us: (base + T).toString(),
    priority,
    referencia_us: (base + E).toString()
  };
}

const CERCA = (a, b) => Math.abs(a - b) <= 1e-9;

// ---------------------------------------------------------------------------
// Tabla de la seccion 14 (T = 4 horas), con valores literales
// ---------------------------------------------------------------------------

const TABLA = [
  // horas, normal, high, critical
  [0, '0.000000000000000', '0.000000000000000', '0.200000000000000'],
  [2, '0.400000000000000', '0.400000000000000', '0.600000000000000'],
  [4, '0.800000000000000', '0.800000000000000', '1.000000000000000'],
  [6, '1.000000000000000', '1.000000000000000', '1.000000000000000']
];

for (const [horas, normal, high, critical] of TABLA) {
  for (const [priority, texto] of [['normal', normal], ['high', high], ['critical', critical]]) {
    test('tabla de la seccion 14: ' + horas + ' h con ' + priority + ' da ' + texto, () => {
      const entrada = shipment({ E: BigInt(horas) * HORA_US, T: 4n * HORA_US, priority });
      const salida = calcular(entrada);
      assert.equal(salida.delay_risk_score_texto, texto);
      assert.ok(CERCA(salida.delay_risk_score, Number(texto)), 'tolerancia 1e-9');
      assert.ok(salida.delay_risk_score >= 0 && salida.delay_risk_score <= 1);
      assert.deepEqual(salida, puntuacionEsperada(entrada), 'oraculo');
    });
  }
}

test('a las 6 horas las tres prioridades alcanzan 1.0 por min(1.0, ...)', () => {
  for (const priority of ['normal', 'high', 'critical']) {
    const salida = calcular(shipment({ E: 6n * HORA_US, T: 4n * HORA_US, priority }));
    assert.equal(salida.delay_risk_score, 1);
    assert.equal(salida.delay_risk_score_texto, '1.000000000000000');
  }
});

test('un tiempo transcurrido muy superior al estimado sigue en 1.0, nunca fuera de 0-1', () => {
  for (const E of [10n * HORA_US, 1000n * HORA_US, 10n ** 15n]) {
    for (const priority of ['normal', 'critical']) {
      const salida = calcular(shipment({ E, T: 4n * HORA_US, priority }));
      assert.equal(salida.delay_risk_score_texto, '1.000000000000000');
      assert.equal(salida.delay_risk_score, 1);
    }
  }
});

test('high no suma nada: es igual a normal en toda la tabla y solo critical suma 0.2', () => {
  for (let minutos = 0; minutos <= 400; minutos += 7) {
    const E = BigInt(minutos) * 60000000n;
    const normal = calcular(shipment({ E, T: 4n * HORA_US, priority: 'normal' }));
    const high = calcular(shipment({ E, T: 4n * HORA_US, priority: 'high' }));
    assert.deepEqual(high, normal);
  }
});

// ---------------------------------------------------------------------------
// Tiempo estimado derivado de las dos fechas
// ---------------------------------------------------------------------------

test('tiempo estimado derivado: con T de 2 h el score cambia respecto a T de 4 h', () => {
  const casos = [
    // E (h), T (h), priority, texto
    [1, 2, 'normal', '0.400000000000000'],
    [2, 2, 'normal', '0.800000000000000'],
    [0, 2, 'critical', '0.200000000000000'],
    [1, 2, 'critical', '0.600000000000000'],
    [2, 2, 'critical', '1.000000000000000'],
    [4, 8, 'normal', '0.400000000000000'],
    [2, 8, 'normal', '0.200000000000000'],
    [0, 8, 'critical', '0.200000000000000'],
    [4, 8, 'critical', '0.600000000000000'],
    [8, 8, 'normal', '0.800000000000000'],
    [10, 8, 'normal', '1.000000000000000'],
    [1, 8, 'normal', '0.100000000000000']
  ];
  for (const [e, t, priority, texto] of casos) {
    const entrada = shipment({ E: BigInt(e) * HORA_US, T: BigInt(t) * HORA_US, priority });
    assert.equal(calcular(entrada).delay_risk_score_texto, texto, e + ' h de ' + t + ' h ' + priority);
    assert.equal(calcular(entrada).delay_risk_score_texto, textoDelScore(entrada.asignado_us, entrada.estimado_us,
      entrada.referencia_us, priority), 'oraculo');
  }
  // Con 2 h transcurridas, T = 2 h y T = 4 h dan scores distintos: ninguna constante de 4 h interviene.
  const conDos = calcular(shipment({ E: 2n * HORA_US, T: 2n * HORA_US })).delay_risk_score;
  const conCuatro = calcular(shipment({ E: 2n * HORA_US, T: 4n * HORA_US })).delay_risk_score;
  assert.notEqual(conDos, conCuatro);
});

// ---------------------------------------------------------------------------
// Microsegundos exactos
// ---------------------------------------------------------------------------

test('un microsegundo de diferencia en el tiempo transcurrido cambia el score normalizado', () => {
  const antes = calcular(shipment({ E: 7n * HORA_US / 2n - 1n, T: 4n * HORA_US }));
  const exacto = calcular(shipment({ E: 7n * HORA_US / 2n, T: 4n * HORA_US }));
  const despues = calcular(shipment({ E: 7n * HORA_US / 2n + 1n, T: 4n * HORA_US }));
  // 4/5 * (12599999999/14400000000) = 0.69999999994444...; 4/5 * (12600000001/14400000000) = 0.70000000005555...
  assert.equal(antes.delay_risk_score_texto, '0.699999999944444');
  assert.equal(exacto.delay_risk_score_texto, '0.700000000000000');
  assert.equal(despues.delay_risk_score_texto, '0.700000000055556');
  assert.ok(antes.delay_risk_score < 0.7 && despues.delay_risk_score > 0.7);
});

test('los microsegundos de las fechas no se truncan a milisegundos', () => {
  // T = 1 s y E = 1 us: 4/5 * 1e-6 = 8e-7 exacto. Truncar a ms daria 0.
  const salida = calcular(shipment({ E: 1n, T: 1000000n }));
  assert.equal(salida.delay_risk_score_texto, '0.000000800000000');
  // Con T = 4 h y E = 1 us: 4/(5*14400000000) = 5.5555...e-11 -> 0.000000000055556.
  assert.equal(calcular(shipment({ E: 1n, T: 4n * HORA_US })).delay_risk_score_texto, '0.000000000055556');
  // T de 1 us mas que 4 h: el estimado derivado incluye ese microsegundo.
  const a = calcular(shipment({ E: 2n * HORA_US, T: 4n * HORA_US }));
  const b = calcular(shipment({ E: 2n * HORA_US, T: 4n * HORA_US + 1n }));
  assert.notEqual(a.delay_risk_score_texto, b.delay_risk_score_texto);
});

test('instantes anteriores a 1970 y superiores a 2^53 - 1 se calculan sin perdida', () => {
  const bases = [
    -62135596800000000n, // 0001-01-01T00:00:00Z
    -1n,
    9007199254740991n, // 2^53 - 1
    253402300799999999n - 4n * HORA_US // 9999-12-31T23:59:59.999999Z menos 4 h
  ];
  for (const base of bases) {
    for (const [E, priority, texto] of [
      [2n * HORA_US, 'normal', '0.400000000000000'],
      [2n * HORA_US, 'critical', '0.600000000000000'],
      [4n * HORA_US, 'normal', '0.800000000000000']
    ]) {
      const entrada = shipment({ base, E, T: 4n * HORA_US, priority });
      assert.equal(calcular(entrada).delay_risk_score_texto, texto, base + ' ' + priority);
    }
  }
});

// ---------------------------------------------------------------------------
// Normalizacion: aritmetica entera y redondeo half-up a 15 decimales
// ---------------------------------------------------------------------------

test('caso frontera de 3.5 h con normal: texto 0.700000000000000 y el numero no es mayor que 0.7', () => {
  const salida = calcular(shipment({ E: 7n * HORA_US / 2n, T: 4n * HORA_US, priority: 'normal' }));
  assert.equal(salida.delay_risk_score_texto, '0.700000000000000');
  assert.equal(salida.delay_risk_score > 0.7, false);
  assert.equal(salida.delay_risk_score, 0.7);
  assert.ok(CERCA(salida.delay_risk_score, 0.7));
  // high (misma formula) tambien: la alerta no debe dispararse en el limite exacto.
  assert.equal(calcular(shipment({ E: 7n * HORA_US / 2n, T: 4n * HORA_US, priority: 'high' })).delay_risk_score > 0.7, false);
});

test('la division en coma flotante habria dado un valor distinto en el caso frontera', () => {
  // Documenta por que el contrato exige aritmetica entera: en coma flotante
  // la formula del spec con 3.5/4 da 0.7000000000000001.
  assert.ok((3.5 / 4) * 0.8 + 0 > 0.7);
  const salida = calcular(shipment({ E: 7n * HORA_US / 2n, T: 4n * HORA_US }));
  assert.equal(salida.delay_risk_score > 0.7, false);
});

test('redondeo half-up a 15 decimales: justo en la mitad sube, por debajo baja, por encima sube', () => {
  // N/D = 4E/(5T). Con E = 1 us y T = 1.6e15 us: N/D = 4/8e15 = 5e-16, exactamente
  // media unidad de 1e-15 -> half-up sube a 1e-15.
  const mitad = calcular({ ...shipment({ E: 1n, T: 1600000000000000n }) });
  assert.equal(mitad.delay_risk_score_texto, '0.000000000000001');
  // T un microsegundo mayor: N/D = 4/(8e15 + 5) < 5e-16 -> baja a 0.
  const debajo = calcular(shipment({ E: 1n, T: 1600000000000001n }));
  assert.equal(debajo.delay_risk_score_texto, '0.000000000000000');
  // T un microsegundo menor: N/D = 4/(8e15 - 5) > 5e-16 -> sube.
  const encima = calcular(shipment({ E: 1n, T: 1599999999999999n }));
  assert.equal(encima.delay_risk_score_texto, '0.000000000000001');
  // Otra mitad exacta: E = 3 us y T = 4.8e15 us dan N/D = 12/2.4e16 = 5e-16, sube a 1e-15.
  const otraMitad = calcular(shipment({ E: 3n, T: 4800000000000000n }));
  assert.equal(otraMitad.delay_risk_score_texto, '0.000000000000001');
});

test('repetidos periodicos: 1/3 baja y 2/3 sube en el digito 15', () => {
  // N/D = 20/60 = 1/3
  assert.equal(calcular(shipment({ E: 5n, T: 12n })).delay_risk_score_texto, '0.333333333333333');
  // N/D = 20/30 = 2/3
  assert.equal(calcular(shipment({ E: 5n, T: 6n })).delay_risk_score_texto, '0.666666666666667');
  // N/D = 4/35 = 0.114285714285714285... -> 0.114285714285714 (digito 16 = 2)
  assert.equal(calcular(shipment({ E: 1n, T: 7n })).delay_risk_score_texto, '0.114285714285714');
  // N/D = 4*6/(5*7) = 24/35 = 0.685714285714285714... -> 0.685714285714286 (digito 16 = 7)
  assert.equal(calcular(shipment({ E: 6n, T: 7n })).delay_risk_score_texto, '0.685714285714286');
});

test('el tope: N = D da 1.000000000000000 y un redondeo que alcanza 1 tambien', () => {
  // 4E = 5T: E = 5 h, T = 4 h.
  assert.equal(calcular(shipment({ E: 5n * HORA_US, T: 4n * HORA_US })).delay_risk_score_texto, '1.000000000000000');
  // Una milesima de microsegundo por debajo no es posible; un microsegundo por debajo:
  assert.equal(calcular(shipment({ E: 5n * HORA_US - 1n, T: 4n * HORA_US })).delay_risk_score_texto, '0.999999999944444');
  // N/D = 1 - 4e-16 (D = 1e16, N = D - 4): rama N < D cuyo redondeo alcanza 10^15.
  const redondeaAUno = calcular(shipment({ E: 2499999999999999n, T: 2000000000000000n }));
  assert.equal(redondeaAUno.delay_risk_score_texto, '1.000000000000000');
  assert.equal(redondeaAUno.delay_risk_score, 1);
});

test('critical: 0.2 de base mas la parte temporal, con tope en 1', () => {
  assert.equal(calcular(shipment({ E: 0n, T: 4n * HORA_US, priority: 'critical' })).delay_risk_score_texto, '0.200000000000000');
  assert.equal(calcular(shipment({ E: 1n * HORA_US, T: 4n * HORA_US, priority: 'critical' })).delay_risk_score_texto, '0.400000000000000');
  assert.equal(calcular(shipment({ E: 4n * HORA_US - 1n, T: 4n * HORA_US, priority: 'critical' })).delay_risk_score_texto, '0.999999999944444');
  // Prioridades distintas de critical no reciben el 0.2.
  for (const priority of ['normal', 'high']) {
    assert.equal(calcular(shipment({ E: 0n, T: 4n * HORA_US, priority })).delay_risk_score_texto, '0.000000000000000');
  }
});

// ---------------------------------------------------------------------------
// Estructura de la salida
// ---------------------------------------------------------------------------

test('la salida tiene exactamente shipment_id, delay_risk_score y delay_risk_score_texto', () => {
  const id = 'AbCdEf01-2345-4789-8aBc-0123456789Ab';
  const salida = calcular(shipment({ E: 2n * HORA_US, T: 4n * HORA_US, id }));
  assert.deepEqual(Object.keys(salida).sort(), ['delay_risk_score', 'delay_risk_score_texto', 'shipment_id']);
  assert.equal(salida.shipment_id, id, 'conserva la capitalizacion original');
  assert.equal(typeof salida.delay_risk_score, 'number');
  assert.equal(typeof salida.delay_risk_score_texto, 'string');
});

test('el texto tiene parte entera, un punto y exactamente quince decimales, y es el mismo decimal que el numero', () => {
  const prng = crearPrng(20261219);
  for (let i = 0; i < 500; i++) {
    const T = BigInt(prng.entero(1, 1000000000));
    const E = BigInt(prng.entero(0, 1500000000));
    const priority = prng.elegir(['normal', 'high', 'critical']);
    const salida = calcular(shipment({ E, T, priority }));
    assert.match(salida.delay_risk_score_texto, /^[01]\.\d{15}$/);
    assert.equal(Number(salida.delay_risk_score_texto), salida.delay_risk_score);
    assert.ok(Number.isFinite(salida.delay_risk_score));
    assert.ok(salida.delay_risk_score >= 0 && salida.delay_risk_score <= 1);
    // La mejor aproximacion en coma flotante del decimal del texto: se serializa y se relee sin cambios.
    assert.equal(JSON.parse(JSON.stringify(salida.delay_risk_score)), salida.delay_risk_score);
  }
});

// ---------------------------------------------------------------------------
// Contraste con el oraculo independiente
// ---------------------------------------------------------------------------

test('todas las combinaciones pequenas de E, T y prioridad coinciden con el oraculo (exacto)', () => {
  let casos = 0;
  for (let T = 1; T <= 40; T++) {
    for (let E = 0; E <= 60; E++) {
      for (const priority of ['normal', 'critical']) {
        const entrada = shipment({ E: BigInt(E), T: BigInt(T), priority });
        assert.deepEqual(calcular(entrada), puntuacionEsperada(entrada), 'E=' + E + ' T=' + T + ' ' + priority);
        casos += 1;
      }
    }
  }
  assert.equal(casos, 40 * 61 * 2);
});

test('mil casos aleatorios con magnitudes de microsegundos a anos coinciden con el oraculo (exacto)', () => {
  const prng = crearPrng(15012026);
  const magnitudes = [10n, 10n ** 6n, 10n ** 9n, 10n ** 12n, 10n ** 14n, 10n ** 15n, 10n ** 16n];
  const bases = [0n, -62135596800000000n, 9007199254740991n, 1768478400000000n, 200000000000000000n];
  for (let i = 0; i < 1000; i++) {
    const magnitud = prng.elegir(magnitudes);
    const T = BigInt(prng.entero(1, 999999999)) * magnitud / 1000000000n + 1n;
    const E = BigInt(prng.entero(0, 1400000000)) * T / 1000000000n;
    const entrada = shipment({
      base: prng.elegir(bases),
      E,
      T,
      priority: prng.elegir(['normal', 'high', 'critical'])
    });
    assert.deepEqual(calcular(entrada), puntuacionEsperada(entrada), JSON.stringify(entrada));
  }
});

test('casos cercanos a las fronteras de redondeo coinciden con el oraculo (exacto)', () => {
  const prng = crearPrng(7);
  for (let i = 0; i < 600; i++) {
    // N/D = k/(2e15) con k impar: mitad exacta; se construye con E = 1.6e15 * E0 / k cuando es entero.
    const k = BigInt(prng.entero(1, 40) * 2 - 1);
    const unidades = BigInt(prng.entero(1, 50));
    const T = 1600000000000000n * unidades;
    // 4E / (5T) = k / 2e15  =>  E = k * T * 5 / (4 * 2e15) = k * unidades * 1e15 * 8 / (8e15)... simplificado:
    const E = (k * T * 5n) / 8000000000000000n;
    for (const delta of [-1n, 0n, 1n]) {
      const E2 = E + delta < 0n ? 0n : E + delta;
      const entrada = shipment({ E: E2, T, priority: 'normal' });
      assert.deepEqual(calcular(entrada), puntuacionEsperada(entrada), JSON.stringify(entrada));
    }
  }
});

test('la logica de calculo no lee el reloj ni usa Date', () => {
  assert.deepEqual(leerDelContexto(contexto, 'globalThis.__usosDeDate'), []);
});
