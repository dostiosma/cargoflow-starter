'use strict';

// Comprobaciones de las estructuras del «Contrato de datos de los fragmentos
// de WF2» (spec, seccion 9): propiedades exactas, tipos e identificadores
// admitidos. Son reglas del contrato escritas aparte; no ejecutan wf2-logic.js.

const assert = require('node:assert/strict');

const CATEGORIAS = [
  'riesgo_actualizado',
  'omitido_por_datos',
  'estado_cambiado',
  'shipment_inexistente',
  'error_de_contrato',
  'resultado_incierto',
  'resultado_inesperado'
];
const CATEGORIA_RESERVADA = 'configuracion_o_autorizacion';
const ETAPAS = ['consulta', 'validacion', 'actualizacion'];
const ACCIONES = ['continuar', 'omitir', 'detener'];
const MOTIVOS_DE_OMISION = [
  'assigned_at_no_interpretable',
  'estimated_delivery_no_interpretable',
  'estimated_delivery_no_posterior',
  'assigned_at_posterior_a_la_referencia',
  'priority_invalida'
];
const PROPIEDADES_DEL_REGISTRO = ['etapa', 'shipment_id', 'categoria', 'codigo_http', 'motivo', 'accion'];
const PATRON_INSTANTE = /^(0|-?[1-9][0-9]*)$/;

function afirmarRegistro(registro, etapaEsperada) {
  assert.equal(Object.prototype.toString.call(registro), '[object Object]');
  for (const clave of Object.keys(registro)) {
    assert.ok(PROPIEDADES_DEL_REGISTRO.includes(clave), 'propiedad no admitida en el registro: ' + clave);
  }
  assert.ok(ETAPAS.includes(registro.etapa), 'etapa ' + registro.etapa);
  if (etapaEsperada !== undefined) {
    assert.equal(registro.etapa, etapaEsperada);
  }
  assert.ok(CATEGORIAS.includes(registro.categoria), 'categoria no admitida: ' + registro.categoria);
  assert.notEqual(registro.categoria, CATEGORIA_RESERVADA);
  assert.ok(ACCIONES.includes(registro.accion), 'accion ' + registro.accion);
  assert.equal(typeof registro.motivo, 'string');
  assert.ok(registro.motivo.length > 0, 'motivo vacio');
  if (Object.prototype.hasOwnProperty.call(registro, 'shipment_id')) {
    assert.equal(typeof registro.shipment_id, 'string');
  }
  if (Object.prototype.hasOwnProperty.call(registro, 'codigo_http')) {
    assert.ok(Number.isInteger(registro.codigo_http), 'codigo_http no entero');
  }
  if (registro.categoria === 'omitido_por_datos') {
    assert.ok(MOTIVOS_DE_OMISION.includes(registro.motivo), 'motivo de omision ' + registro.motivo);
    assert.equal(registro.accion, 'omitir');
    assert.equal(registro.etapa, 'validacion');
    assert.ok(!Object.prototype.hasOwnProperty.call(registro, 'codigo_http'));
  }
}

// Estructura de la salida de `validar` (spec, «Fragmento `validacion`»).
function afirmarSalidaDeValidar(salida) {
  assert.deepEqual(Object.keys(salida).sort(), ['accion', 'omitidos', 'para_calcular', 'recibidos', 'registros']);
  assert.ok(['continuar', 'detener'].includes(salida.accion));
  assert.ok(Number.isInteger(salida.recibidos) && salida.recibidos >= 0);
  assert.ok(Number.isInteger(salida.omitidos) && salida.omitidos >= 0);
  assert.ok(Array.isArray(salida.para_calcular));
  assert.ok(Array.isArray(salida.registros));
  for (const registro of salida.registros) {
    afirmarRegistro(registro);
  }
  if (salida.accion === 'detener') {
    assert.deepEqual(salida.para_calcular, []);
    assert.equal(salida.omitidos, 0);
    assert.equal(salida.registros.length, 1);
    assert.notEqual(salida.registros[0].categoria, 'omitido_por_datos');
    assert.equal(salida.registros[0].accion, 'detener');
    assert.equal(salida.registros[0].etapa, 'consulta');
  } else {
    assert.equal(salida.recibidos, salida.omitidos + salida.para_calcular.length);
    assert.equal(salida.registros.length, salida.omitidos);
    for (const registro of salida.registros) {
      assert.equal(registro.categoria, 'omitido_por_datos');
    }
    for (const shipment of salida.para_calcular) {
      assert.deepEqual(Object.keys(shipment).sort(),
        ['asignado_us', 'estimado_us', 'priority', 'referencia_us', 'shipment_id']);
      assert.equal(typeof shipment.shipment_id, 'string');
      assert.match(shipment.asignado_us, PATRON_INSTANTE);
      assert.match(shipment.estimado_us, PATRON_INSTANTE);
      assert.match(shipment.referencia_us, PATRON_INSTANTE);
      assert.ok(['normal', 'high', 'critical'].includes(shipment.priority));
    }
  }
}

// Estructura de la salida de `clasificar` (spec, «Fragmento `clasificacion`»).
function afirmarSalidaDeClasificar(salida) {
  assert.deepEqual(Object.keys(salida).sort(), ['accion', 'actualizado', 'registro']);
  assert.ok(['continuar', 'detener'].includes(salida.accion));
  assert.equal(typeof salida.actualizado, 'boolean');
  afirmarRegistro(salida.registro, 'actualizacion');
  assert.equal(salida.registro.accion, salida.accion);
  assert.notEqual(salida.registro.categoria, 'omitido_por_datos');
  assert.equal(salida.actualizado, salida.registro.categoria === 'riesgo_actualizado');
}

function afirmarResumen(resumen) {
  assert.deepEqual(Object.keys(resumen).sort(), ['actualizados', 'omitidos', 'patch_intentados', 'recibidos']);
  for (const clave of Object.keys(resumen)) {
    assert.ok(Number.isInteger(resumen[clave]) && resumen[clave] >= 0, clave);
  }
}

module.exports = {
  CATEGORIAS,
  CATEGORIA_RESERVADA,
  ETAPAS,
  ACCIONES,
  MOTIVOS_DE_OMISION,
  afirmarRegistro,
  afirmarSalidaDeValidar,
  afirmarSalidaDeClasificar,
  afirmarResumen
};
