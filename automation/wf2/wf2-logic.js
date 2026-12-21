// Fuente canonica de la logica de WF2 (spec, seccion 9: «Contrato de datos de
// los fragmentos de WF2» y «Fase F2b de WF2: logica canonica aislada»).
//
// Este archivo NO es un programa: contiene cuatro fragmentos independientes,
// uno por nodo Code de WF2. Cada fragmento es el texto comprendido entre su
// linea de apertura y su linea de cierre (sin incluirlas) y se evalua por
// separado y en un contexto aislado. Por eso varias constantes y funciones
// auxiliares se repiten en mas de un fragmento: un fragmento no importa
// archivos ni hace referencia a otro.
//
// Reglas comunes de los fragmentos (las comprueban las pruebas de
// automation/wf2/tests/):
//   - JSON puro de entrada y de salida; nunca BigInt, Date, undefined ni NaN.
//     Los instantes y las duraciones viajan como cadenas decimales de
//     microsegundos enteros.
//   - Una funcion nunca modifica su entrada.
//   - Sin API de n8n y sin return de nivel superior.
//   - Solo referencia() lee el reloj, una vez por llamada.
//
// Un cambio de la logica se hace aqui y se vuelve a exportar; las pruebas
// ejecutan el texto de estos fragmentos, no una copia.

// ==== FRAGMENTO referencia ====
// Captura del reloj: unica funcion de WF2 que lo lee, exactamente una vez por
// llamada. La conversion a microsegundos se hace en BigInt, sin multiplicar
// antes en Number, y el resultado viaja como cadena decimal.
function referencia() {
  const referenciaUs = BigInt(Date.now()) * 1000n;
  return { referencia_us: referenciaUs.toString() };
}
// ==== FIN FRAGMENTO referencia ====

// ==== FRAGMENTO validacion ====
// Validacion de la lista de Shipments (spec, seccion 9: orden de las
// comprobaciones de contrato, gramatica de fechas y datos validos). Logica
// pura: el instante de referencia llega en la entrada y nada aqui lee el
// reloj.

const PATRON_UUID = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const PATRON_INSTANTE = /^(0|-?[1-9][0-9]*)$/;
const PATRON_FECHA = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(?:(Z)|([+-])(\d{2}):(\d{2}))?$/;
const PRIORIDADES = ['normal', 'high', 'critical'];
const PROPIEDADES_EXIGIDAS = ['assigned_at', 'estimated_delivery', 'priority'];
const MINIMO_US = BigInt(diasDesdeEpoca(1, 1, 1)) * 86400000000n;
const MAXIMO_US = BigInt(diasDesdeEpoca(9999, 12, 31)) * 86400000000n + 86399999999n;

function esObjetoJson(valor) {
  return valor !== null && typeof valor === 'object' &&
    Object.prototype.toString.call(valor) === '[object Object]';
}

function tienePropiedad(objeto, nombre) {
  return Object.prototype.hasOwnProperty.call(objeto, nombre);
}

function esUuid(valor) {
  return typeof valor === 'string' && PATRON_UUID.test(valor);
}

// Minusculas solo para A-Z: los UUID validos son ASCII y la comparacion no
// depende de reglas de mayusculas de Unicode ni de la configuracion regional.
function minusculasAscii(texto) {
  let resultado = '';
  for (let i = 0; i < texto.length; i++) {
    const codigo = texto.charCodeAt(i);
    resultado += codigo >= 65 && codigo <= 90
      ? String.fromCharCode(codigo + 32)
      : texto.charAt(i);
  }
  return resultado;
}

function esBisiesto(anio) {
  return (anio % 4 === 0 && anio % 100 !== 0) || anio % 400 === 0;
}

function diasDelMes(anio, mes) {
  if (mes === 2) {
    return esBisiesto(anio) ? 29 : 28;
  }
  return (mes === 4 || mes === 6 || mes === 9 || mes === 11) ? 30 : 31;
}

// Dias desde 1970-01-01 para una fecha del calendario gregoriano (anio >= 1).
// Aritmetica entera; no depende de ninguna zona horaria ni de funciones de
// fecha de la plataforma.
function diasDesdeEpoca(anio, mes, dia) {
  const y = mes <= 2 ? anio - 1 : anio;
  const era = Math.floor(y / 400);
  const anioDeEra = y - era * 400;
  const mesDesdeMarzo = (mes + 9) % 12;
  const diaDelAnio = Math.floor((153 * mesDesdeMarzo + 2) / 5) + dia - 1;
  const diaDeEra = anioDeEra * 365 + Math.floor(anioDeEra / 4) -
    Math.floor(anioDeEra / 100) + diaDelAnio;
  return era * 146097 + diaDeEra - 719468;
}

// Gramatica de fechas de WF2. Devuelve el instante UTC en microsegundos
// (BigInt) o null si el valor no es una fecha valida de la gramatica.
function interpretarFecha(texto) {
  if (typeof texto !== 'string') {
    return null;
  }
  const partes = PATRON_FECHA.exec(texto);
  if (partes === null) {
    return null;
  }
  const anio = Number(partes[1]);
  const mes = Number(partes[2]);
  const dia = Number(partes[3]);
  const hora = Number(partes[4]);
  const minuto = Number(partes[5]);
  const segundo = Number(partes[6]);
  if (anio < 1 || mes < 1 || mes > 12) {
    return null;
  }
  if (dia < 1 || dia > diasDelMes(anio, mes)) {
    return null;
  }
  if (hora > 23 || minuto > 59 || segundo > 59) {
    return null;
  }
  let fraccion = 0n;
  if (partes[7] !== undefined) {
    fraccion = BigInt((partes[7] + '000000').slice(0, 6));
  }
  let desfaseSegundos = 0n;
  if (partes[9] !== undefined) {
    const horasDesfase = Number(partes[10]);
    const minutosDesfase = Number(partes[11]);
    if (horasDesfase > 23 || minutosDesfase > 59) {
      return null;
    }
    const magnitud = BigInt((horasDesfase * 60 + minutosDesfase) * 60);
    desfaseSegundos = partes[9] === '-' ? -magnitud : magnitud;
  }
  const segundosLocales = BigInt(diasDesdeEpoca(anio, mes, dia)) * 86400n +
    BigInt(hora * 3600 + minuto * 60 + segundo);
  const instante = (segundosLocales - desfaseSegundos) * 1000000n + fraccion;
  if (instante < MINIMO_US || instante > MAXIMO_US) {
    return null;
  }
  return instante;
}

function nuevoRegistro(etapa, shipmentId, categoria, codigoHttp, motivo, accion) {
  const registro = { etapa: etapa };
  if (shipmentId !== undefined) {
    registro.shipment_id = shipmentId;
  }
  registro.categoria = categoria;
  if (codigoHttp !== undefined) {
    registro.codigo_http = codigoHttp;
  }
  registro.motivo = motivo;
  registro.accion = accion;
  return registro;
}

function salidaDetener(recibidos, registro) {
  return {
    accion: 'detener',
    recibidos: recibidos,
    omitidos: 0,
    para_calcular: [],
    registros: [registro]
  };
}

function errorDeContrato(shipmentId, motivo) {
  return nuevoRegistro('consulta', shipmentId, 'error_de_contrato', undefined, motivo, 'detener');
}

// Comprobacion 1: resultado de la consulta. Devuelve el registro de parada si
// la consulta no es un 200, o null si es un 200 y hay que revisar el cuerpo.
function registroDeConsultaFallida(consulta) {
  if (!esObjetoJson(consulta)) {
    return nuevoRegistro('consulta', undefined, 'resultado_inesperado', undefined,
      'la llamada de la consulta no tiene la forma definida por el contrato', 'detener');
  }
  if (consulta.tipo === 'fallo') {
    if (consulta.fallo === 'timeout') {
      return nuevoRegistro('consulta', undefined, 'resultado_incierto', undefined,
        'la consulta termino por timeout: no hubo respuesta utilizable', 'detener');
    }
    if (consulta.fallo === 'comunicacion') {
      return nuevoRegistro('consulta', undefined, 'resultado_incierto', undefined,
        'error de comunicacion en la consulta: no hubo respuesta utilizable', 'detener');
    }
    return nuevoRegistro('consulta', undefined, 'resultado_inesperado', undefined,
      'la consulta fallo con un tipo de fallo que el contrato no define', 'detener');
  }
  if (consulta.tipo !== 'respuesta') {
    return nuevoRegistro('consulta', undefined, 'resultado_inesperado', undefined,
      'la llamada de la consulta no tiene la forma definida por el contrato', 'detener');
  }
  const codigo = consulta.codigo_http;
  if (!Number.isInteger(codigo)) {
    return nuevoRegistro('consulta', undefined, 'resultado_inesperado', undefined,
      'la respuesta de la consulta no trae un codigo HTTP entero', 'detener');
  }
  if (codigo === 200) {
    return null;
  }
  return nuevoRegistro('consulta', undefined, 'resultado_inesperado', codigo,
    'la consulta respondio con el codigo ' + codigo + ' y el contrato solo preve 200', 'detener');
}

function validar(entrada) {
  if (!esObjetoJson(entrada)) {
    return salidaDetener(0, nuevoRegistro('consulta', undefined, 'resultado_inesperado',
      undefined, 'la entrada de validar no es un objeto JSON', 'detener'));
  }

  // (1) Resultado de la consulta.
  const consultaFallida = registroDeConsultaFallida(entrada.consulta);
  if (consultaFallida !== null) {
    return salidaDetener(0, consultaFallida);
  }

  // (2) El cuerpo es una lista.
  const lista = entrada.consulta.cuerpo;
  if (!Array.isArray(lista)) {
    return salidaDetener(0, errorDeContrato(undefined,
      'el cuerpo de la respuesta no es una lista JSON'));
  }

  // (3) Cada elemento es un objeto JSON (ni lista ni null).
  for (let i = 0; i < lista.length; i++) {
    if (!esObjetoJson(lista[i])) {
      return salidaDetener(0, errorDeContrato(undefined,
        'el elemento ' + i + ' de la lista no es un objeto JSON'));
    }
  }
  const recibidos = lista.length;

  // (4) Cada elemento tiene un id presente y valido (UUID 8-4-4-4-12).
  for (let i = 0; i < lista.length; i++) {
    if (!tienePropiedad(lista[i], 'id')) {
      return salidaDetener(recibidos, errorDeContrato(undefined,
        'el elemento ' + i + ' no tiene la propiedad id'));
    }
    if (!esUuid(lista[i].id)) {
      return salidaDetener(recibidos, errorDeContrato(undefined,
        'el elemento ' + i + ' tiene un id que no es un UUID valido'));
    }
  }

  // (5) Sin id duplicados (comparacion sin distinguir mayusculas).
  const vistos = new Set();
  for (let i = 0; i < lista.length; i++) {
    const clave = minusculasAscii(lista[i].id);
    if (vistos.has(clave)) {
      return salidaDetener(recibidos, errorDeContrato(lista[i].id,
        'el id del elemento ' + i + ' repite el de un elemento anterior'));
    }
    vistos.add(clave);
  }

  // (6) Propiedades exigidas presentes, comprobadas en este orden.
  for (let i = 0; i < lista.length; i++) {
    for (let j = 0; j < PROPIEDADES_EXIGIDAS.length; j++) {
      if (!tienePropiedad(lista[i], PROPIEDADES_EXIGIDAS[j])) {
        return salidaDetener(recibidos, errorDeContrato(lista[i].id,
          'al elemento ' + i + ' le falta la propiedad ' + PROPIEDADES_EXIGIDAS[j]));
      }
    }
  }

  if (recibidos === 0) {
    return { accion: 'continuar', recibidos: 0, omitidos: 0, para_calcular: [], registros: [] };
  }

  const referenciaTexto = entrada.referencia_us;
  if (typeof referenciaTexto !== 'string' || !PATRON_INSTANTE.test(referenciaTexto)) {
    return salidaDetener(recibidos, nuevoRegistro('consulta', undefined, 'resultado_inesperado',
      undefined, 'referencia_us no es un instante en microsegundos valido', 'detener'));
  }
  const referenciaUs = BigInt(referenciaTexto);

  // Condiciones de datos, en el orden 1-4; solo se registra la primera
  // incumplida de cada Shipment.
  const paraCalcular = [];
  const registros = [];
  for (let i = 0; i < lista.length; i++) {
    const elemento = lista[i];
    let motivo = null;
    let estimado = null;
    const asignado = interpretarFecha(elemento.assigned_at);
    if (asignado === null) {
      motivo = 'assigned_at_no_interpretable';
    } else {
      estimado = interpretarFecha(elemento.estimated_delivery);
      if (estimado === null) {
        motivo = 'estimated_delivery_no_interpretable';
      } else if (estimado <= asignado) {
        motivo = 'estimated_delivery_no_posterior';
      } else if (asignado > referenciaUs) {
        motivo = 'assigned_at_posterior_a_la_referencia';
      } else if (PRIORIDADES.indexOf(elemento.priority) === -1) {
        motivo = 'priority_invalida';
      }
    }
    if (motivo !== null) {
      registros.push(nuevoRegistro('validacion', elemento.id, 'omitido_por_datos',
        undefined, motivo, 'omitir'));
    } else {
      paraCalcular.push({
        shipment_id: elemento.id,
        asignado_us: asignado.toString(),
        estimado_us: estimado.toString(),
        priority: elemento.priority,
        referencia_us: referenciaTexto
      });
    }
  }
  return {
    accion: 'continuar',
    recibidos: recibidos,
    omitidos: registros.length,
    para_calcular: paraCalcular,
    registros: registros
  };
}
// ==== FIN FRAGMENTO validacion ====

// ==== FRAGMENTO calculo ====
// Calculo exacto de delay_risk_score (spec, seccion 6, «Calculo exacto»).
// Todo en BigInt, sin division de coma flotante. Solo se llama con un
// Shipment valido: no repite la validacion.
function calcular(entrada) {
  const asignado = BigInt(entrada.asignado_us);
  const transcurrido = BigInt(entrada.referencia_us) - asignado;
  const estimado = BigInt(entrada.estimado_us) - asignado;
  const critico = entrada.priority === 'critical' ? 1n : 0n;

  const numerador = 4n * transcurrido + critico * estimado;
  const denominador = 5n * estimado;

  let texto;
  if (numerador >= denominador) {
    texto = '1.000000000000000';
  } else {
    // Redondeo half-up a 15 decimales en aritmetica entera.
    const cociente = (2n * numerador * 10n ** 15n + denominador) / (2n * denominador);
    const digitos = cociente.toString().padStart(16, '0');
    texto = digitos.slice(0, digitos.length - 15) + '.' + digitos.slice(digitos.length - 15);
  }
  return {
    shipment_id: entrada.shipment_id,
    delay_risk_score: Number(texto),
    delay_risk_score_texto: texto
  };
}
// ==== FIN FRAGMENTO calculo ====

// ==== FRAGMENTO clasificacion ====
// Clasificacion de la respuesta del PATCH de riesgo y resumen de la pasada
// (spec, seccion 9: «Errores de FastAPI en WF2», «Contrato de la respuesta
// 200 del PATCH» y «Resumen de la pasada»). Logica pura.
//
// Categorias admitidas: riesgo_actualizado, omitido_por_datos,
// estado_cambiado, shipment_inexistente, error_de_contrato,
// resultado_incierto y resultado_inesperado. La categoria reservada
// configuracion_o_autorizacion no se emite nunca.

const TOLERANCIA_ABSOLUTA = 1e-9;

function esObjetoJson(valor) {
  return valor !== null && typeof valor === 'object' &&
    Object.prototype.toString.call(valor) === '[object Object]';
}

function tienePropiedad(objeto, nombre) {
  return Object.prototype.hasOwnProperty.call(objeto, nombre);
}

function minusculasAscii(texto) {
  let resultado = '';
  for (let i = 0; i < texto.length; i++) {
    const codigo = texto.charCodeAt(i);
    resultado += codigo >= 65 && codigo <= 90
      ? String.fromCharCode(codigo + 32)
      : texto.charAt(i);
  }
  return resultado;
}

function resultadoPatch(shipmentId, categoria, codigoHttp, motivo, accion) {
  const registro = { etapa: 'actualizacion' };
  if (shipmentId !== undefined) {
    registro.shipment_id = shipmentId;
  }
  registro.categoria = categoria;
  if (codigoHttp !== undefined) {
    registro.codigo_http = codigoHttp;
  }
  registro.motivo = motivo;
  registro.accion = accion;
  return {
    accion: accion,
    actualizado: categoria === 'riesgo_actualizado',
    registro: registro
  };
}

// Devuelve null si el cuerpo de un 200 cumple el contrato, o un texto con el
// primer punto incumplido. No incluye contenido del cuerpo en el texto.
function incumplimientoDel200(cuerpo, idSolicitado, scoreEnviado) {
  if (!esObjetoJson(cuerpo)) {
    return 'el cuerpo de la respuesta 200 no es un objeto JSON';
  }
  if (typeof cuerpo.id !== 'string' || typeof idSolicitado !== 'string' ||
      minusculasAscii(cuerpo.id) !== minusculasAscii(idSolicitado)) {
    return 'el id de la respuesta no es el del Shipment solicitado';
  }
  if (!tienePropiedad(cuerpo, 'delay_risk_score')) {
    return 'la respuesta no incluye delay_risk_score';
  }
  const score = cuerpo.delay_risk_score;
  if (typeof score !== 'number') {
    return 'delay_risk_score de la respuesta no es un numero JSON';
  }
  if (!Number.isFinite(score)) {
    return 'delay_risk_score de la respuesta no es finito';
  }
  if (score < 0 || score > 1) {
    return 'delay_risk_score de la respuesta esta fuera del rango 0-1';
  }
  if (typeof scoreEnviado !== 'number' ||
      !(Math.abs(score - scoreEnviado) <= TOLERANCIA_ABSOLUTA)) {
    return 'delay_risk_score de la respuesta difiere del enviado en mas de 1e-9';
  }
  return null;
}

function clasificar(entrada) {
  const valida = esObjetoJson(entrada);
  const idSolicitado = valida && typeof entrada.shipment_id === 'string'
    ? entrada.shipment_id
    : undefined;
  const scoreEnviado = valida ? entrada.delay_risk_score_enviado : undefined;
  const llamada = valida ? entrada.llamada : undefined;

  if (!esObjetoJson(llamada)) {
    return resultadoPatch(idSolicitado, 'resultado_inesperado', undefined,
      'la llamada del PATCH no tiene la forma definida por el contrato', 'detener');
  }
  if (llamada.tipo === 'fallo') {
    if (llamada.fallo === 'timeout') {
      return resultadoPatch(idSolicitado, 'resultado_incierto', undefined,
        'el PATCH termino por timeout: no se sabe si el score quedo persistido', 'detener');
    }
    if (llamada.fallo === 'comunicacion') {
      return resultadoPatch(idSolicitado, 'resultado_incierto', undefined,
        'error de comunicacion en el PATCH: no se sabe si el score quedo persistido', 'detener');
    }
    return resultadoPatch(idSolicitado, 'resultado_inesperado', undefined,
      'el PATCH fallo con un tipo de fallo que el contrato no define', 'detener');
  }
  if (llamada.tipo !== 'respuesta') {
    return resultadoPatch(idSolicitado, 'resultado_inesperado', undefined,
      'la llamada del PATCH no tiene la forma definida por el contrato', 'detener');
  }

  const codigo = llamada.codigo_http;
  if (!Number.isInteger(codigo)) {
    return resultadoPatch(idSolicitado, 'resultado_inesperado', undefined,
      'la respuesta del PATCH no trae un codigo HTTP entero', 'detener');
  }
  if (codigo === 200) {
    const incumplimiento = incumplimientoDel200(llamada.cuerpo, idSolicitado, scoreEnviado);
    if (incumplimiento === null) {
      return resultadoPatch(idSolicitado, 'riesgo_actualizado', codigo,
        'el PATCH devolvio 200 y la respuesta cumple el contrato', 'continuar');
    }
    return resultadoPatch(idSolicitado, 'error_de_contrato', codigo, incumplimiento, 'detener');
  }
  if (codigo === 400) {
    return resultadoPatch(idSolicitado, 'estado_cambiado', codigo,
      'el Shipment ya no esta en in_transit (400)', 'continuar');
  }
  if (codigo === 404) {
    return resultadoPatch(idSolicitado, 'shipment_inexistente', codigo,
      'el Shipment no existe (404)', 'continuar');
  }
  if (codigo === 422) {
    return resultadoPatch(idSolicitado, 'error_de_contrato', codigo,
      'FastAPI rechazo el body del PATCH (422)', 'detener');
  }
  if (codigo >= 500 && codigo <= 599 && codigo !== 503) {
    return resultadoPatch(idSolicitado, 'resultado_incierto', codigo,
      'respuesta 5xx: no se sabe si el score quedo persistido', 'detener');
  }
  return resultadoPatch(idSolicitado, 'resultado_inesperado', codigo,
    'el PATCH respondio con el codigo ' + codigo + ', que el contrato no preve como continuable', 'detener');
}

// Resumen de una pasada que termino sin detenerse: solo admite resultados con
// accion continuar. Rechazar un resultado que detiene evita presentar una
// pasada detenida como una pasada con resumen.
function resumir(entrada) {
  const resultados = entrada.resultados;
  let actualizados = 0;
  for (let i = 0; i < resultados.length; i++) {
    const resultado = resultados[i];
    if (!esObjetoJson(resultado) || resultado.accion !== 'continuar') {
      throw new Error('resumir solo admite resultados de una pasada que termino sin detenerse');
    }
    if (resultado.actualizado === true) {
      actualizados++;
    }
  }
  return {
    recibidos: entrada.recibidos,
    omitidos: entrada.omitidos,
    patch_intentados: resultados.length,
    actualizados: actualizados
  };
}
// ==== FIN FRAGMENTO clasificacion ====
