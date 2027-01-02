// ==== ADAPTADOR referencia ====
const salidaReferencia = referencia();

return [
  {
    json: salidaReferencia
  }
];
// ==== FIN ADAPTADOR referencia ====

// ==== ADAPTADOR validacion ====
function adaptadorValidacionEsObjeto(valor) {
  return valor !== null &&
    typeof valor === 'object' &&
    Object.prototype.toString.call(valor) === '[object Object]';
}

function adaptadorValidacionTiene(objeto, propiedad) {
  return Object.prototype.hasOwnProperty.call(objeto, propiedad);
}

function adaptadorValidacionFallo() {
  return { tipo: 'fallo', fallo: 'no_reconocido' };
}

function adaptadorValidacionConstruirLlamada(item) {
  if (!adaptadorValidacionEsObjeto(item) ||
      !adaptadorValidacionEsObjeto(item.json)) {
    return adaptadorValidacionFallo();
  }

  const datos = item.json;

  // Reconocimiento de errores de n8n.
  if (adaptadorValidacionTiene(datos, 'error')) {
    const propiedadesPermitidas = ['error', 'details'];

    if (adaptadorValidacionTiene(datos, 'statusCode') ||
        adaptadorValidacionTiene(datos, 'body') ||
        Object.keys(datos).some(
          propiedad => !propiedadesPermitidas.includes(propiedad)
        )) {
      return adaptadorValidacionFallo();
    }

    const error = datos.error;
    const errorEsObjeto = adaptadorValidacionEsObjeto(error);

    if (typeof error !== 'string' && !errorEsObjeto) {
      return adaptadorValidacionFallo();
    }

    if (errorEsObjeto) {
      const propiedadesError = ['message', 'name', 'stack', 'code', 'input'];

      if (Object.keys(error).some(
        propiedad => !propiedadesError.includes(propiedad)
      )) {
        return adaptadorValidacionFallo();
      }

      for (const propiedad of ['message', 'name', 'stack', 'code', 'input']) {
        if (adaptadorValidacionTiene(error, propiedad) &&
            typeof error[propiedad] !== 'string') {
          return adaptadorValidacionFallo();
        }
      }
    }

    if (adaptadorValidacionTiene(datos, 'details')) {
      const details = datos.details;

      if (details !== null && !adaptadorValidacionEsObjeto(details)) {
        return adaptadorValidacionFallo();
      }

      if (adaptadorValidacionEsObjeto(details)) {
        const propiedadesDetails = ['message', 'description', 'httpCode', 'body', 'context'];

        if (Object.keys(details).some(
          propiedad => !propiedadesDetails.includes(propiedad)
        )) {
          return adaptadorValidacionFallo();
        }

        if (adaptadorValidacionTiene(details, 'context')) {
          const context = details.context;

          if (!adaptadorValidacionEsObjeto(context) ||
              Object.keys(context).some(propiedad => propiedad !== 'itemIndex') ||
              (adaptadorValidacionTiene(context, 'itemIndex') &&
               (!Number.isInteger(context.itemIndex) || context.itemIndex < 0))) {
            return adaptadorValidacionFallo();
          }
        }
      }
    }

    if (errorEsObjeto) {
      if (error.code === 'ECONNREFUSED') {
        return { tipo: 'fallo', fallo: 'comunicacion' };
      }

      if (error.code === 'ECONNABORTED' &&
          typeof error.message === 'string' &&
          /timeout/i.test(error.message)) {
        return { tipo: 'fallo', fallo: 'timeout' };
      }
    }

    return adaptadorValidacionFallo();
  }

  // Reconocimiento de respuestas HTTP.
  const propiedadesPermitidas = [
    'headers',
    'statusCode',
    'statusMessage',
    'body'
  ];

  if (!adaptadorValidacionTiene(datos, 'statusCode') ||
      !Number.isInteger(datos.statusCode) ||
      !adaptadorValidacionTiene(datos, 'headers') ||
      !adaptadorValidacionEsObjeto(datos.headers) ||
      Object.keys(datos).some(
        propiedad => !propiedadesPermitidas.includes(propiedad)
      )) {
    return adaptadorValidacionFallo();
  }

  let cuerpo;

  if (!adaptadorValidacionTiene(datos, 'body') ||
      typeof datos.body === 'undefined') {
    cuerpo = '';
  } else {
    const body = datos.body;

    if (body !== null &&
        typeof body === 'object') {
      return adaptadorValidacionFallo();
    }

    if (typeof body === 'number' && !Number.isFinite(body)) {
      return adaptadorValidacionFallo();
    }

    if (typeof body !== 'string' &&
        typeof body !== 'number' &&
        typeof body !== 'boolean' &&
        body !== null) {
      return adaptadorValidacionFallo();
    }

    if (typeof body === 'string') {
      try {
        cuerpo = JSON.parse(body);
      } catch {
        cuerpo = body;
      }
    } else {
      cuerpo = body;
    }
  }

  return {
    tipo: 'respuesta',
    codigo_http: datos.statusCode,
    cuerpo: cuerpo
  };
}

const itemsHttpValidacion = $input.all();

const nodoReferenciaValidacion = $('referencia');

if (!nodoReferenciaValidacion.isExecuted) {
  throw new Error('El nodo referencia no se ha ejecutado');
}

const itemsReferenciaValidacion = nodoReferenciaValidacion.all();

if (!Array.isArray(itemsReferenciaValidacion) ||
    itemsReferenciaValidacion.length !== 1 ||
    !adaptadorValidacionEsObjeto(itemsReferenciaValidacion[0].json) ||
    Object.keys(itemsReferenciaValidacion[0].json).length !== 1 ||
    typeof itemsReferenciaValidacion[0].json.referencia_us !== 'string' ||
    !/^(0|-?[1-9][0-9]*)$/.test(
      itemsReferenciaValidacion[0].json.referencia_us
    )) {
  throw new Error('El nodo referencia no produjo un único instante válido');
}

const llamadaValidacion = itemsHttpValidacion.length === 1
  ? adaptadorValidacionConstruirLlamada(itemsHttpValidacion[0])
  : adaptadorValidacionFallo();

const salidaValidacion = validar({
  referencia_us: itemsReferenciaValidacion[0].json.referencia_us,
  consulta: llamadaValidacion
});

return [{ json: salidaValidacion }];
// ==== FIN ADAPTADOR validacion ====

// ==== ADAPTADOR calculo ====
function adaptadorCalculoEsObjeto(valor) {
  return valor !== null &&
    typeof valor === 'object' &&
    Object.prototype.toString.call(valor) === '[object Object]';
}

function adaptadorCalculoTiene(objeto, propiedad) {
  return Object.prototype.hasOwnProperty.call(objeto, propiedad);
}

const itemsEntradaCalculo = $input.all();

if (itemsEntradaCalculo.length !== 1) {
  throw new Error('El nodo calculo debe recibir exactamente un ítem');
}

const itemCalculo = itemsEntradaCalculo[0];

if (!adaptadorCalculoEsObjeto(itemCalculo) ||
    !adaptadorCalculoEsObjeto(itemCalculo.json)) {
  throw new Error('El ítem recibido por calculo no tiene un objeto JSON válido');
}

const entradaCalculo = itemCalculo.json;

const propiedadesCalculo = [
  'shipment_id',
  'asignado_us',
  'estimado_us',
  'priority',
  'referencia_us'
];

if (Object.keys(entradaCalculo).length !== propiedadesCalculo.length ||
    propiedadesCalculo.some(
      propiedad => !adaptadorCalculoTiene(entradaCalculo, propiedad)
    )) {
  throw new Error('El Shipment recibido por calculo no cumple la estructura esperada');
}

if (typeof entradaCalculo.shipment_id !== 'string' ||
    entradaCalculo.shipment_id.length === 0) {
  throw new Error('shipment_id debe ser un texto no vacío');
}

const patronInstanteCalculo = /^(0|-?[1-9][0-9]*)$/;

for (const propiedad of ['asignado_us', 'estimado_us', 'referencia_us']) {
  if (typeof entradaCalculo[propiedad] !== 'string' ||
      !patronInstanteCalculo.test(entradaCalculo[propiedad])) {
    throw new Error(propiedad + ' debe ser un entero decimal en cadena');
  }
}

if (!['normal', 'high', 'critical'].includes(entradaCalculo.priority)) {
  throw new Error('priority no pertenece a los valores admitidos');
}

const salidaCalculo = calcular(entradaCalculo);

return [{ json: salidaCalculo }];
// ==== FIN ADAPTADOR calculo ====

// ==== ADAPTADOR clasificacion ====
function adaptadorClasificacionEsObjeto(valor) {
  return valor !== null &&
    typeof valor === 'object' &&
    Object.prototype.toString.call(valor) === '[object Object]';
}

function adaptadorClasificacionTiene(objeto, propiedad) {
  return Object.prototype.hasOwnProperty.call(objeto, propiedad);
}

function adaptadorClasificacionFallo() {
  return { tipo: 'fallo', fallo: 'no_reconocido' };
}

function adaptadorClasificacionConstruirLlamada(item) {
  if (!adaptadorClasificacionEsObjeto(item) ||
      !adaptadorClasificacionEsObjeto(item.json)) {
    return adaptadorClasificacionFallo();
  }

  const datos = item.json;

  // Reconocimiento de errores de n8n.
  if (adaptadorClasificacionTiene(datos, 'error')) {
    const propiedadesPermitidas = ['error', 'details'];

    if (adaptadorClasificacionTiene(datos, 'statusCode') ||
        adaptadorClasificacionTiene(datos, 'body') ||
        Object.keys(datos).some(
          propiedad => !propiedadesPermitidas.includes(propiedad)
        )) {
      return adaptadorClasificacionFallo();
    }

    const error = datos.error;
    const errorEsObjeto = adaptadorClasificacionEsObjeto(error);

    if (typeof error !== 'string' && !errorEsObjeto) {
      return adaptadorClasificacionFallo();
    }

    if (errorEsObjeto) {
      const propiedadesError = ['message', 'name', 'stack', 'code', 'input'];

      if (Object.keys(error).some(
        propiedad => !propiedadesError.includes(propiedad)
      )) {
        return adaptadorClasificacionFallo();
      }

      for (const propiedad of ['message', 'name', 'stack', 'code', 'input']) {
        if (adaptadorClasificacionTiene(error, propiedad) &&
            typeof error[propiedad] !== 'string') {
          return adaptadorClasificacionFallo();
        }
      }
    }

    if (adaptadorClasificacionTiene(datos, 'details')) {
      const details = datos.details;

      if (details !== null && !adaptadorClasificacionEsObjeto(details)) {
        return adaptadorClasificacionFallo();
      }

      if (adaptadorClasificacionEsObjeto(details)) {
        const propiedadesDetails = ['message', 'description', 'httpCode', 'body', 'context'];

        if (Object.keys(details).some(
          propiedad => !propiedadesDetails.includes(propiedad)
        )) {
          return adaptadorClasificacionFallo();
        }

        if (adaptadorClasificacionTiene(details, 'context')) {
          const context = details.context;

          if (!adaptadorClasificacionEsObjeto(context) ||
              Object.keys(context).some(propiedad => propiedad !== 'itemIndex') ||
              (adaptadorClasificacionTiene(context, 'itemIndex') &&
               (!Number.isInteger(context.itemIndex) || context.itemIndex < 0))) {
            return adaptadorClasificacionFallo();
          }
        }
      }
    }

    if (errorEsObjeto) {
      if (error.code === 'ECONNREFUSED') {
        return { tipo: 'fallo', fallo: 'comunicacion' };
      }

      if (error.code === 'ECONNABORTED' &&
          typeof error.message === 'string' &&
          /timeout/i.test(error.message)) {
        return { tipo: 'fallo', fallo: 'timeout' };
      }
    }

    return adaptadorClasificacionFallo();
  }

  // Reconocimiento de respuestas HTTP.
  const propiedadesPermitidas = [
    'headers',
    'statusCode',
    'statusMessage',
    'body'
  ];

  if ((adaptadorClasificacionTiene(datos, 'statusMessage') &&
       typeof datos.statusMessage !== 'string') ||
      !adaptadorClasificacionTiene(datos, 'statusCode') ||
      !Number.isInteger(datos.statusCode) ||
      !adaptadorClasificacionTiene(datos, 'headers') ||
      !adaptadorClasificacionEsObjeto(datos.headers) ||
      Object.keys(datos).some(
        propiedad => !propiedadesPermitidas.includes(propiedad)
      )) {
    return adaptadorClasificacionFallo();
  }

  let cuerpo;

  if (!adaptadorClasificacionTiene(datos, 'body') ||
      typeof datos.body === 'undefined') {
    cuerpo = '';
  } else {
    const body = datos.body;

    if (body !== null && typeof body === 'object') {
      return adaptadorClasificacionFallo();
    }

    if (typeof body === 'number' && !Number.isFinite(body)) {
      return adaptadorClasificacionFallo();
    }

    if (typeof body !== 'string' &&
        typeof body !== 'number' &&
        typeof body !== 'boolean' &&
        body !== null) {
      return adaptadorClasificacionFallo();
    }

    if (typeof body === 'string') {
      try {
        cuerpo = JSON.parse(body);
      } catch {
        cuerpo = body;
      }
    } else {
      cuerpo = body;
    }
  }

  return {
    tipo: 'respuesta',
    codigo_http: datos.statusCode,
    cuerpo: cuerpo
  };
}

const itemsHttpClasificacion = $input.all();

// Recuperar el Shipment que originó esta petición PATCH.
const nodoCalculoClasificacion = $('cálculo');

if (!nodoCalculoClasificacion.isExecuted) {
  throw new Error('El nodo cálculo no se ha ejecutado');
}

const itemCalculoClasificacion =
  nodoCalculoClasificacion.itemMatching(0);

if (!adaptadorClasificacionEsObjeto(itemCalculoClasificacion) ||
    !adaptadorClasificacionEsObjeto(itemCalculoClasificacion.json)) {
  throw new Error('No se pudo recuperar el Shipment vinculado al PATCH');
}

const datosCalculoClasificacion = itemCalculoClasificacion.json;
const propiedadesCalculoClasificacion = [
  'shipment_id',
  'delay_risk_score',
  'delay_risk_score_texto'
];

if (Object.keys(datosCalculoClasificacion).length !==
      propiedadesCalculoClasificacion.length ||
    propiedadesCalculoClasificacion.some(
      propiedad => !adaptadorClasificacionTiene(
        datosCalculoClasificacion, propiedad
      )
    )) {
  throw new Error('El resultado vinculado de cálculo tiene una estructura inesperada');
}

if (typeof datosCalculoClasificacion.shipment_id !== 'string' ||
    datosCalculoClasificacion.shipment_id.length === 0 ||
    typeof datosCalculoClasificacion.delay_risk_score !== 'number' ||
    !Number.isFinite(datosCalculoClasificacion.delay_risk_score) ||
    datosCalculoClasificacion.delay_risk_score < 0 ||
    datosCalculoClasificacion.delay_risk_score > 1 ||
    typeof datosCalculoClasificacion.delay_risk_score_texto !== 'string' ||
    !/^[01]\.\d{15}$/.test(
      datosCalculoClasificacion.delay_risk_score_texto
    ) ||
    Number(datosCalculoClasificacion.delay_risk_score_texto) !==
      datosCalculoClasificacion.delay_risk_score) {
  throw new Error('El resultado vinculado de cálculo no es válido');
}

const llamadaClasificacion = itemsHttpClasificacion.length === 1
  ? adaptadorClasificacionConstruirLlamada(itemsHttpClasificacion[0])
  : adaptadorClasificacionFallo();

const salidaClasificacion = clasificar({
  shipment_id: datosCalculoClasificacion.shipment_id,
  delay_risk_score_enviado: datosCalculoClasificacion.delay_risk_score,
  llamada: llamadaClasificacion
});

return [{ json: salidaClasificacion }];
// ==== FIN ADAPTADOR clasificacion ====

// ==== ADAPTADOR resumen ====
function adaptadorResumenEsObjeto(valor) {
  return valor !== null &&
    typeof valor === 'object' &&
    Object.prototype.toString.call(valor) === '[object Object]';
}

function adaptadorResumenTiene(objeto, propiedad) {
  return Object.prototype.hasOwnProperty.call(objeto, propiedad);
}

function adaptadorResumenPropiedadesExactas(objeto, propiedades) {
  return adaptadorResumenEsObjeto(objeto) &&
    Object.keys(objeto).length === propiedades.length &&
    propiedades.every(
      propiedad => adaptadorResumenTiene(objeto, propiedad)
    );
}

function adaptadorResumenFallar(mensaje) {
  throw new Error('Integridad del resumen: ' + mensaje);
}

// Recuperar la validación, que se ejecutó una sola vez por pasada.
const nodoValidacionResumen = $('validación');

if (!nodoValidacionResumen.isExecuted) {
  adaptadorResumenFallar('el nodo validación no se ha ejecutado');
}

const itemsValidacionResumen = nodoValidacionResumen.all();

if (!Array.isArray(itemsValidacionResumen) ||
    itemsValidacionResumen.length !== 1 ||
    !adaptadorResumenEsObjeto(itemsValidacionResumen[0]) ||
    !adaptadorResumenEsObjeto(itemsValidacionResumen[0].json)) {
  adaptadorResumenFallar('validación no produjo exactamente un ítem JSON');
}

const datosValidacionResumen = itemsValidacionResumen[0].json;

const propiedadesValidacionResumen = [
  'accion',
  'recibidos',
  'omitidos',
  'para_calcular',
  'registros'
];

if (!adaptadorResumenPropiedadesExactas(
      datosValidacionResumen, propiedadesValidacionResumen
    ) ||
    datosValidacionResumen.accion !== 'continuar' ||
    !Number.isInteger(datosValidacionResumen.recibidos) ||
    datosValidacionResumen.recibidos < 0 ||
    !Number.isInteger(datosValidacionResumen.omitidos) ||
    datosValidacionResumen.omitidos < 0 ||
    datosValidacionResumen.omitidos > datosValidacionResumen.recibidos ||
    !Array.isArray(datosValidacionResumen.para_calcular) ||
    !Array.isArray(datosValidacionResumen.registros)) {
  adaptadorResumenFallar('la salida de validación no cumple su contrato');
}

const shipmentsResumen = datosValidacionResumen.para_calcular;
const registrosOmitidosResumen = datosValidacionResumen.registros;

if (shipmentsResumen.length !==
      datosValidacionResumen.recibidos - datosValidacionResumen.omitidos ||
    registrosOmitidosResumen.length !== datosValidacionResumen.omitidos) {
  adaptadorResumenFallar('los contadores de validación son inconsistentes');
}

for (let i = 0; i < shipmentsResumen.length; i++) {
  if (!adaptadorResumenEsObjeto(shipmentsResumen[i]) ||
      typeof shipmentsResumen[i].shipment_id !== 'string' ||
      shipmentsResumen[i].shipment_id.length === 0) {
    adaptadorResumenFallar(
      'el Shipment válido en la posición ' + i + ' no tiene identificador'
    );
  }
}

// Done entrega los resultados acumulados.
// Si no hay Shipments válidos, la rama directa desde validación
// llega a este nodo y los resultados deben ser una lista vacía.
const itemsEntradaResumen = $input.all();
let resultadosResumen;

if (shipmentsResumen.length === 0) {
  if (!Array.isArray(itemsEntradaResumen) ||
      itemsEntradaResumen.length !== 1) {
    adaptadorResumenFallar(
      'la ruta sin Shipments válidos debe entregar un único ítem'
    );
  }

  resultadosResumen = [];
} else {
  if (!Array.isArray(itemsEntradaResumen) ||
      itemsEntradaResumen.length !== shipmentsResumen.length) {
    adaptadorResumenFallar(
      'la cantidad de resultados de done no coincide con para_calcular'
    );
  }

  resultadosResumen = itemsEntradaResumen.map((item, indice) => {
    if (!adaptadorResumenEsObjeto(item) ||
        !adaptadorResumenEsObjeto(item.json)) {
      adaptadorResumenFallar(
        'el resultado de done en la posición ' + indice + ' no es JSON'
      );
    }

    return item.json;
  });
}

// Comprobar estructura, acción, identidad y orden de cada resultado.
let resultados400404Resumen = 0;
let actualizadosResumen = 0;

for (let i = 0; i < resultadosResumen.length; i++) {
  const resultado = resultadosResumen[i];

  if (!adaptadorResumenPropiedadesExactas(
        resultado, ['accion', 'actualizado', 'registro']
      ) ||
      resultado.accion !== 'continuar' ||
      typeof resultado.actualizado !== 'boolean' ||
      !adaptadorResumenPropiedadesExactas(
        resultado.registro,
        [
          'etapa',
          'shipment_id',
          'categoria',
          'codigo_http',
          'motivo',
          'accion'
        ]
      )) {
    adaptadorResumenFallar(
      'el resultado en la posición ' + i + ' no cumple el contrato'
    );
  }

  const registro = resultado.registro;

  if (registro.etapa !== 'actualizacion' ||
      registro.accion !== 'continuar' ||
      typeof registro.shipment_id !== 'string' ||
      registro.shipment_id !== shipmentsResumen[i].shipment_id ||
      typeof registro.motivo !== 'string') {
    adaptadorResumenFallar(
      'el resultado en la posición ' + i +
      ' no corresponde al Shipment esperado'
    );
  }

  const codigosPorCategoria = {
    riesgo_actualizado: 200,
    estado_cambiado: 400,
    shipment_inexistente: 404
  };

  if (!adaptadorResumenTiene(
        codigosPorCategoria, registro.categoria
      ) ||
      registro.codigo_http !== codigosPorCategoria[registro.categoria]) {
    adaptadorResumenFallar(
      'la categoría y el código HTTP no corresponden en la posición ' + i
    );
  }

  const fueActualizado = registro.categoria === 'riesgo_actualizado';

  if (resultado.actualizado !== fueActualizado) {
    adaptadorResumenFallar(
      'el indicador actualizado no corresponde a la categoría en la posición ' + i
    );
  }

  if (fueActualizado) {
    actualizadosResumen++;
  } else {
    resultados400404Resumen++;
  }
}

// Ejecutar la función canónica únicamente después de validar la integridad.
const salidaResumen = resumir({
  recibidos: datosValidacionResumen.recibidos,
  omitidos: datosValidacionResumen.omitidos,
  resultados: resultadosResumen
});

if (!adaptadorResumenPropiedadesExactas(
      salidaResumen,
      ['recibidos', 'omitidos', 'patch_intentados', 'actualizados']
    ) ||
    Object.values(salidaResumen).some(
      valor => !Number.isInteger(valor) || valor < 0
    )) {
  adaptadorResumenFallar('resumir produjo contadores inválidos');
}

// Las dos igualdades del contrato de Resumen de la pasada.
if (salidaResumen.recibidos !==
      salidaResumen.omitidos + salidaResumen.patch_intentados) {
  adaptadorResumenFallar(
    'recibidos no equivale a omitidos más patch_intentados'
  );
}

if (salidaResumen.patch_intentados - salidaResumen.actualizados !==
      resultados400404Resumen) {
  adaptadorResumenFallar(
    'los PATCH no actualizados no coinciden con los resultados 400 y 404'
  );
}

if (salidaResumen.actualizados !== actualizadosResumen) {
  adaptadorResumenFallar(
    'el contador actualizados no coincide con los resultados'
  );
}

return [{ json: salidaResumen }];
// ==== FIN ADAPTADOR resumen ====
