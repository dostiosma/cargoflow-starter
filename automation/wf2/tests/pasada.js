'use strict';

// Harness de prueba que emula el cableado secuencial de una pasada de WF2
// (spec, seccion 9, «Arquitectura de WF2 en n8n») sobre las funciones de los
// fragmentos: validar -> para cada Shipment valido, de uno en uno: calcular ->
// PATCH simulado -> clasificar -> continuar o detener -> resumir.
//
// NO es n8n ni un adaptador de n8n: no reproduce Loop Over Items, Stop And
// Error ni el transporte de datos, que siguen pendientes de verificar. Solo
// decide lo que el contrato asigna a la accion de cada resultado (detener corta
// la pasada) y registra las peticiones PATCH que un nodo HTTP Request habria
// enviado, para comprobar que no se envia ninguna despues de detener.

const { llamar } = require('./harness');

// funciones: { validar, calcular, clasificar, resumir } de los fragmentos.
// responderPatch(peticion, indice) devuelve la `llamada` simulada del PATCH.
function simularPasada(funciones, entrada) {
  const peticiones = [];
  const resultados = [];
  const registros = [];

  const validacion = llamar(funciones.validar, {
    referencia_us: entrada.referencia_us,
    consulta: entrada.consulta
  });
  registros.push(...validacion.registros);
  if (validacion.accion === 'detener') {
    return { estado: 'fallida', validacion, peticiones, resultados, registros, resumen: null };
  }

  for (const shipment of validacion.para_calcular) {
    const calculo = llamar(funciones.calcular, shipment);
    const peticion = {
      shipment_id: calculo.shipment_id,
      cuerpo: { delay_risk_score: calculo.delay_risk_score }
    };
    peticiones.push(peticion);
    const llamadaPatch = entrada.responderPatch(peticion, peticiones.length - 1);
    const resultado = llamar(funciones.clasificar, {
      shipment_id: calculo.shipment_id,
      delay_risk_score_enviado: calculo.delay_risk_score,
      llamada: llamadaPatch
    });
    resultados.push(resultado);
    registros.push(resultado.registro);
    if (resultado.accion === 'detener') {
      return { estado: 'fallida', validacion, peticiones, resultados, registros, resumen: null };
    }
  }

  const resumen = llamar(funciones.resumir, {
    recibidos: validacion.recibidos,
    omitidos: validacion.omitidos,
    resultados
  });
  return { estado: 'correcta', validacion, peticiones, resultados, registros, resumen };
}

module.exports = { simularPasada };
