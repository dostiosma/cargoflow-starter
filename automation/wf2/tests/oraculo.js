'use strict';

// Oraculo independiente de la logica de WF2 (spec, seccion 14, «Reloj
// inyectado y oraculo independiente»).
//
// No importa ni ejecuta nada de ../wf2-logic.js ni del harness. Calcula los
// resultados esperados a partir de las fechas de entrada y del reloj fijo con
// un metodo distinto al del codigo bajo prueba:
//   - Fechas: lectura caracter a caracter (sin expresiones regulares) y dias
//     desde 1970 sumando anio por anio (sin la formula de dias del calendario).
//   - Score: fraccion exacta N/D en BigInt y division larga digito a digito;
//     el redondeo half-up a 15 decimales se decide con el digito 16 (sin la
//     formula (2*N*10^15 + D) / (2*D)).
//   - Clasificacion: tablas de codigos y categorias del spec.
// Sus resultados se contrastan ademas con los valores literales de la tabla de
// la seccion 14 y con los instantes de Python en casos-fechas.js
// (oraculo.test.js).

const MINIMO_ORACULO_US = -62135596800000000n; // 0001-01-01T00:00:00Z
const MAXIMO_ORACULO_US = 253402300799999999n; // 9999-12-31T23:59:59.999999Z

const MOTIVO_LIBRE = '<texto explicativo>';

function esAnioBisiesto(anio) {
  if (anio % 400 === 0) {
    return true;
  }
  if (anio % 100 === 0) {
    return false;
  }
  return anio % 4 === 0;
}

function diasEnMes(anio, mes) {
  const tabla = [31, esAnioBisiesto(anio) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return tabla[mes - 1];
}

// Dias entre 1970-01-01 y el 1 de enero de `anio`, sumando anio por anio.
function diasHastaInicioDeAnio(anio) {
  let dias = 0;
  if (anio >= 1970) {
    for (let a = 1970; a < anio; a++) {
      dias += esAnioBisiesto(a) ? 366 : 365;
    }
  } else {
    for (let a = anio; a < 1970; a++) {
      dias -= esAnioBisiesto(a) ? 366 : 365;
    }
  }
  return dias;
}

function diasDesdeEpoca(anio, mes, dia) {
  let dias = diasHastaInicioDeAnio(anio);
  for (let m = 1; m < mes; m++) {
    dias += diasEnMes(anio, m);
  }
  return dias + (dia - 1);
}

function esDigitoAscii(caracter) {
  return caracter !== undefined && caracter.length === 1 && caracter >= '0' && caracter <= '9';
}

// Devuelve el instante en microsegundos (BigInt) o null si el texto no es una
// fecha de la gramatica de WF2.
function instanteDeTexto(texto) {
  if (typeof texto !== 'string') {
    return null;
  }
  let posicion = 0;

  function digitos(cantidad) {
    let valor = 0;
    for (let k = 0; k < cantidad; k++) {
      const caracter = texto[posicion + k];
      if (!esDigitoAscii(caracter)) {
        return null;
      }
      valor = valor * 10 + (caracter.charCodeAt(0) - 48);
    }
    posicion += cantidad;
    return valor;
  }

  function simbolo(esperado) {
    if (texto[posicion] === esperado) {
      posicion += 1;
      return true;
    }
    return false;
  }

  const anio = digitos(4);
  if (anio === null || !simbolo('-')) return null;
  const mes = digitos(2);
  if (mes === null || !simbolo('-')) return null;
  const dia = digitos(2);
  if (dia === null || !simbolo('T')) return null;
  const hora = digitos(2);
  if (hora === null || !simbolo(':')) return null;
  const minuto = digitos(2);
  if (minuto === null || !simbolo(':')) return null;
  const segundo = digitos(2);
  if (segundo === null) return null;

  let microsegundos = 0;
  if (simbolo('.')) {
    let cuantos = 0;
    let fraccion = '';
    while (esDigitoAscii(texto[posicion])) {
      fraccion += texto[posicion];
      posicion += 1;
      cuantos += 1;
    }
    if (cuantos < 1 || cuantos > 6) return null;
    while (fraccion.length < 6) {
      fraccion += '0';
    }
    microsegundos = Number(fraccion);
  }

  let signoDesfase = 0;
  let minutosDesfase = 0;
  if (simbolo('Z')) {
    signoDesfase = 0;
  } else if (texto[posicion] === '+' || texto[posicion] === '-') {
    signoDesfase = texto[posicion] === '+' ? 1 : -1;
    posicion += 1;
    const horasDesfase = digitos(2);
    if (horasDesfase === null || !simbolo(':')) return null;
    const minDesfase = digitos(2);
    if (minDesfase === null) return null;
    if (horasDesfase > 23 || minDesfase > 59) return null;
    minutosDesfase = horasDesfase * 60 + minDesfase;
  }
  if (posicion !== texto.length) {
    return null;
  }

  if (anio < 1) return null;
  if (mes < 1 || mes > 12) return null;
  if (dia < 1 || dia > diasEnMes(anio, mes)) return null;
  if (hora > 23 || minuto > 59 || segundo > 59) return null;

  const segundosLocales = BigInt(diasDesdeEpoca(anio, mes, dia)) * 86400n +
    BigInt(hora) * 3600n + BigInt(minuto) * 60n + BigInt(segundo);
  const segundosUtc = segundosLocales - BigInt(signoDesfase) * BigInt(minutosDesfase) * 60n;
  const instante = segundosUtc * 1000000n + BigInt(microsegundos);
  if (instante < MINIMO_ORACULO_US || instante > MAXIMO_ORACULO_US) {
    return null;
  }
  return instante;
}

// Score exacto por division larga. Devuelve el texto con 15 decimales.
function textoDelScore(asignadoUs, estimadoUs, referenciaUs, prioridad) {
  const transcurrido = BigInt(referenciaUs) - BigInt(asignadoUs);
  const estimado = BigInt(estimadoUs) - BigInt(asignadoUs);
  const critico = prioridad === 'critical' ? 1n : 0n;
  // risk_crudo = (tiempo_transcurrido / tiempo_estimado) * 4/5 + critico * 1/5
  const numerador = transcurrido * 4n + critico * estimado;
  const denominador = estimado * 5n;
  if (numerador >= denominador) {
    return '1.000000000000000';
  }
  let resto = numerador;
  let digitos = '';
  for (let i = 0; i < 16; i++) {
    resto *= 10n;
    digitos += (resto / denominador).toString();
    resto %= denominador;
  }
  let enMillonesDeMillar = BigInt(digitos.slice(0, 15));
  if (digitos[15] >= '5') {
    enMillonesDeMillar += 1n;
  }
  if (enMillonesDeMillar === 1000000000000000n) {
    return '1.000000000000000';
  }
  return '0.' + enMillonesDeMillar.toString().padStart(15, '0');
}

function puntuacionEsperada(entrada) {
  const texto = textoDelScore(entrada.asignado_us, entrada.estimado_us,
    entrada.referencia_us, entrada.priority);
  return {
    shipment_id: entrada.shipment_id,
    delay_risk_score: Number(texto),
    delay_risk_score_texto: texto
  };
}

function referenciaEsperada(milisegundos) {
  return { referencia_us: (BigInt(milisegundos) * 1000n).toString() };
}

// ---------------------------------------------------------------------------
// Validacion
// ---------------------------------------------------------------------------

const CARACTERES_UUID = '0123456789abcdefABCDEF';

function esUuidDelOraculo(valor) {
  if (typeof valor !== 'string' || valor.length !== 36) {
    return false;
  }
  for (let i = 0; i < 36; i++) {
    const guion = i === 8 || i === 13 || i === 18 || i === 23;
    if (guion ? valor[i] !== '-' : CARACTERES_UUID.indexOf(valor[i]) === -1) {
      return false;
    }
  }
  return true;
}

function esObjeto(valor) {
  return typeof valor === 'object' && valor !== null && !Array.isArray(valor);
}

function registroEsperado(etapa, shipmentId, categoria, codigoHttp, motivo, accion) {
  const registro = { etapa };
  if (shipmentId !== undefined) registro.shipment_id = shipmentId;
  registro.categoria = categoria;
  if (codigoHttp !== undefined) registro.codigo_http = codigoHttp;
  registro.motivo = motivo;
  registro.accion = accion;
  return registro;
}

function paradaEsperada(recibidos, registro) {
  return { accion: 'detener', recibidos, omitidos: 0, para_calcular: [], registros: [registro] };
}

// Resultado esperado de validar para una entrada dentro del contrato. Los
// motivos que el spec deja libres llevan MOTIVO_LIBRE.
function validacionEsperada(entrada) {
  const consulta = entrada.consulta;

  // (1) resultado de la consulta
  if (consulta.tipo === 'fallo') {
    return paradaEsperada(0, registroEsperado('consulta', undefined, 'resultado_incierto',
      undefined, MOTIVO_LIBRE, 'detener'));
  }
  if (consulta.codigo_http !== 200) {
    return paradaEsperada(0, registroEsperado('consulta', undefined, 'resultado_inesperado',
      consulta.codigo_http, MOTIVO_LIBRE, 'detener'));
  }
  const cuerpo = consulta.cuerpo;
  const contrato = (shipmentId) => registroEsperado('consulta', shipmentId,
    'error_de_contrato', undefined, MOTIVO_LIBRE, 'detener');

  // (2) lista
  if (!Array.isArray(cuerpo)) {
    return paradaEsperada(0, contrato(undefined));
  }
  // (3) objetos
  if (!cuerpo.every(esObjeto)) {
    return paradaEsperada(0, contrato(undefined));
  }
  const recibidos = cuerpo.length;
  // (4) id presente y valido
  if (!cuerpo.every((e) => Object.keys(e).includes('id') && esUuidDelOraculo(e.id))) {
    return paradaEsperada(recibidos, contrato(undefined));
  }
  // (5) duplicados sin distinguir mayusculas
  for (let i = 1; i < cuerpo.length; i++) {
    const anteriores = cuerpo.slice(0, i).map((e) => e.id.toLowerCase());
    if (anteriores.includes(cuerpo[i].id.toLowerCase())) {
      return paradaEsperada(recibidos, contrato(cuerpo[i].id));
    }
  }
  // (6) propiedades exigidas
  for (const elemento of cuerpo) {
    for (const propiedad of ['assigned_at', 'estimated_delivery', 'priority']) {
      if (!Object.keys(elemento).includes(propiedad)) {
        return paradaEsperada(recibidos, contrato(elemento.id));
      }
    }
  }

  const referenciaUs = BigInt(entrada.referencia_us);
  const paraCalcular = [];
  const registros = [];
  for (const elemento of cuerpo) {
    const asignado = instanteDeTexto(elemento.assigned_at);
    const estimado = asignado === null ? null : instanteDeTexto(elemento.estimated_delivery);
    let motivo = null;
    if (asignado === null) {
      motivo = 'assigned_at_no_interpretable';
    } else if (estimado === null) {
      motivo = 'estimated_delivery_no_interpretable';
    } else if (!(estimado - asignado > 0n)) {
      motivo = 'estimated_delivery_no_posterior';
    } else if (asignado - referenciaUs > 0n) {
      motivo = 'assigned_at_posterior_a_la_referencia';
    } else if (!['normal', 'high', 'critical'].includes(elemento.priority)) {
      motivo = 'priority_invalida';
    }
    if (motivo === null) {
      paraCalcular.push({
        shipment_id: elemento.id,
        asignado_us: asignado.toString(),
        estimado_us: estimado.toString(),
        priority: elemento.priority,
        referencia_us: entrada.referencia_us
      });
    } else {
      registros.push(registroEsperado('validacion', elemento.id, 'omitido_por_datos',
        undefined, motivo, 'omitir'));
    }
  }
  return {
    accion: 'continuar',
    recibidos,
    omitidos: registros.length,
    para_calcular: paraCalcular,
    registros
  };
}

// ---------------------------------------------------------------------------
// Clasificacion
// ---------------------------------------------------------------------------

// Tabla del PATCH (spec, «Categorias y acciones»): codigo -> [categoria, accion].
function categoriaPatchPorCodigo(codigo) {
  if (codigo === 400) return ['estado_cambiado', 'continuar'];
  if (codigo === 404) return ['shipment_inexistente', 'continuar'];
  if (codigo === 422) return ['error_de_contrato', 'detener'];
  if (codigo >= 500 && codigo <= 599 && codigo !== 503) return ['resultado_incierto', 'detener'];
  return ['resultado_inesperado', 'detener'];
}

function cumpleContratoDel200(cuerpo, idSolicitado, enviado) {
  if (!esObjeto(cuerpo)) return false;
  if (typeof cuerpo.id !== 'string' || cuerpo.id.toLowerCase() !== idSolicitado.toLowerCase()) return false;
  if (!Object.keys(cuerpo).includes('delay_risk_score')) return false;
  const score = cuerpo.delay_risk_score;
  if (typeof score !== 'number' || !Number.isFinite(score)) return false;
  if (score < 0 || score > 1) return false;
  return Math.abs(score - enviado) <= 1e-9;
}

function clasificacionEsperada(entrada) {
  const { shipment_id: id, delay_risk_score_enviado: enviado, llamada } = entrada;
  const resultado = (categoria, accion, codigo) => ({
    accion,
    actualizado: categoria === 'riesgo_actualizado',
    registro: registroEsperado('actualizacion', id, categoria, codigo, MOTIVO_LIBRE, accion)
  });
  if (llamada.tipo === 'fallo') {
    return resultado('resultado_incierto', 'detener', undefined);
  }
  const codigo = llamada.codigo_http;
  if (codigo === 200) {
    return cumpleContratoDel200(llamada.cuerpo, id, enviado)
      ? resultado('riesgo_actualizado', 'continuar', 200)
      : resultado('error_de_contrato', 'detener', 200);
  }
  const [categoria, accion] = categoriaPatchPorCodigo(codigo);
  return resultado(categoria, accion, codigo);
}

// Resumen esperado a partir de la lista de llamadas del PATCH de una pasada.
function resumenEsperado(recibidos, omitidos, llamadasDelPatch, enviados, ids) {
  let actualizados = 0;
  llamadasDelPatch.forEach((llamada, i) => {
    const veredicto = clasificacionEsperada({
      shipment_id: ids[i],
      delay_risk_score_enviado: enviados[i],
      llamada
    });
    if (veredicto.actualizado) actualizados += 1;
  });
  return { recibidos, omitidos, patch_intentados: llamadasDelPatch.length, actualizados };
}

// Sustituye los motivos que el spec deja libres por MOTIVO_LIBRE tras
// comprobar que son texto no vacio. Los motivos de omision (identificadores
// del spec) se conservan para compararlos exactamente.
function normalizarMotivosLibres(salida) {
  function normalizarRegistro(registro) {
    if (registro.categoria !== 'omitido_por_datos') {
      if (typeof registro.motivo !== 'string' || registro.motivo.length === 0) {
        throw new Error('motivo explicativo ausente o vacio: ' + JSON.stringify(registro));
      }
      return Object.assign({}, registro, { motivo: MOTIVO_LIBRE });
    }
    return registro;
  }
  if (Array.isArray(salida.registros)) {
    return Object.assign({}, salida, { registros: salida.registros.map(normalizarRegistro) });
  }
  if (salida.registro !== undefined) {
    return Object.assign({}, salida, { registro: normalizarRegistro(salida.registro) });
  }
  return salida;
}

module.exports = {
  MOTIVO_LIBRE,
  instanteDeTexto,
  textoDelScore,
  puntuacionEsperada,
  referenciaEsperada,
  validacionEsperada,
  clasificacionEsperada,
  resumenEsperado,
  categoriaPatchPorCodigo,
  normalizarMotivosLibres,
  esUuidDelOraculo
};
