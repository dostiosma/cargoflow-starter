'use strict';
// Arnés sintético: motor de ejecución real (n8n-core) y nodo IF real, sin servidor n8n.
// Se usa una carpeta temporal para no leer ni escribir ~/.n8n.
process.env.N8N_USER_FOLDER = require('node:fs').mkdtempSync(require('node:path').join(require('node:os').tmpdir(), 'n8n-arnes-'));
const wf = require('n8n-workflow');
const { WorkflowExecute } = require('n8n-core');
const { IfV2 } = require('./IfV2.js');

const CUR = "$('resumen').isExecuted && $('resumen').all().length === 1";
const ALT = "$('resumen').isExecuted && $node[\"resumen\"].runIndex === 0 && $('resumen').all().length === 1";
const PROBES = { isExecuted: "$('resumen').isExecuted", nodeRunIndex: '$node["resumen"].runIndex',
  allLength: "$('resumen').all().length", modernRunIndex: "$('resumen').runIndex", ownRunIndex: '$runIndex' };

// Nodos sustitutos. "plan" indica qué hace cada invocación del nodo "resumen".
let plan = [], calls = 0, seen = {}, order = [];
const desc = (name, inputs = ['main'], outputs = ['main']) =>
  ({ displayName: name, name, group: ['transform'], version: 1, description: '', defaults: {}, inputs, outputs, properties: [] });
const types = {
  'test.pass': { description: desc('pass'), async execute() { order.push(this.getNode().name); return [this.getInputData()]; } },
  'test.source': { description: desc('source'), async execute() { return [this.getNode().name in seen.skip ? [] : this.getInputData()]; } },
  'test.resumen': { description: desc('resumen'), async execute() {
    order.push('resumen'); const step = plan[calls++];
    if (step === 'throw') throw new Error('fallo transitorio inyectado');
    if (step === null) return null;
    return [step.map((v) => ({ json: { v } }))];
  } },
  'test.probe': { description: { ...desc('probe'), properties: Object.keys(PROBES).map((k) => ({ displayName: k, name: k, type: 'string', default: '' })) },
    async execute() {
      order.push('probe');
      for (const k of Object.keys(PROBES)) {
        try { seen[k] = this.getNodeParameter(k, 0); } catch (e) { seen[k] = 'ERR: ' + e.message; }
      }
      return [this.getInputData()];
    } },
  'n8n-nodes-base.if': new IfV2({ displayName: 'If', name: 'if', group: ['transform'], description: '' }),
};
const nodeTypes = { getByName: (t) => types[t], getByNameAndVersion: (t) => types[t], getKnownTypes: () => ({}) };

const node = (name, type, y, parameters = {}, extra = {}) =>
  ({ id: name, name, type, typeVersion: type === 'n8n-nodes-base.if' ? 2.3 : 1, position: [0, y], parameters, ...extra });
const ifParams = (expr) => ({ conditions: { options: { caseSensitive: true, leftValue: '', typeValidation: 'strict', version: 3 },
  conditions: [{ id: 'c', leftValue: '={{ ' + expr + ' }}', rightValue: '', operator: { type: 'boolean', operation: 'true', singleValue: true } }],
  combinator: 'and' }, options: {} });
const link = (n) => ({ node: n, type: 'main', index: 0 });

async function runCase(steps, resumenExtra = {}) {
  plan = steps; calls = 0; order = [];
  const nSources = resumenExtra.retryOnFail ? 1 : Math.max(steps.length, 1);
  seen = { skip: steps.length === 0 ? { src1: true } : {} };
  const sources = Array.from({ length: nSources }, (_, i) => 'src' + (i + 1));
  const nodes = [
    node('start', 'test.pass', 0),
    ...sources.map((s, i) => node(s, 'test.source', 100 * i)),
    node('resumen', 'test.resumen', 0, {}, resumenExtra),
    node('guardiaActual', 'n8n-nodes-base.if', 1000, ifParams(CUR)),
    node('guardiaAlternativa', 'n8n-nodes-base.if', 1100, ifParams(ALT)),
    node('probe', 'test.probe', 1200, Object.fromEntries(Object.entries(PROBES).map(([k, e]) => [k, '={{ ' + e + ' }}']))),
    ...['actualSi', 'actualNo', 'altSi', 'altNo'].map((n, i) => node(n, 'test.pass', 1000 + i * 10)),
  ];
  const connections = {
    start: { main: [[...sources.map(link), link('guardiaActual'), link('guardiaAlternativa'), link('probe')]] },
    guardiaActual: { main: [[link('actualSi')], [link('actualNo')]] },
    guardiaAlternativa: { main: [[link('altSi')], [link('altNo')]] },
  };
  for (const s of sources) connections[s] = { main: [[link('resumen')]] };
  const workflow = new wf.Workflow({ id: 'w', name: 'w', nodes, connections, active: false, nodeTypes, settings: { executionOrder: 'v1' } });
  const additionalData = { executionId: '1', restApiUrl: 'http://localhost:1/rest', instanceBaseUrl: 'http://localhost:1', webhookBaseUrl: 'http://localhost:1/webhook', webhookWaitingBaseUrl: 'http://localhost:1/webhook-waiting',
    webhookTestBaseUrl: 'http://localhost:1/webhook-test', formWaitingBaseUrl: 'http://localhost:1/form-waiting', variables: {}, credentialsHelper: {}, hooks: { runHook: async () => {}, handlers: {} } };
  const run = await new WorkflowExecute(additionalData, 'trigger').run({ workflow, startNode: workflow.getNode('start') });
  const rd = run.data.resultData.runData;
  const branch = (si, no) => (rd[si] ? 'true' : rd[no] ? 'false' : 'sin salida');
  return {
    status: run.status, error: run.data.resultData.error?.message,
    // En la salida, "reg n / m": n = entradas de "resumen" en runData; m = llamadas a execute() del
    // nodo sustituto. No son m ejecuciones equivalentes del nodo: en K la segunda llamada devuelve
    // null y no deja entrada; en L las dos llamadas son dos intentos de una sola ejecución.
    registradas: (rd.resumen || []).length, invocaciones: calls,
    isExecuted: seen.isExecuted, runIndex: seen.nodeRunIndex, allLength: seen.allLength,
    actual: branch('actualSi', 'actualNo'), alternativa: branch('altSi', 'altNo'),
    modernRunIndex: seen.modernRunIndex, ownRunIndex: seen.ownRunIndex,
    guardiaAlFinal: order.lastIndexOf('resumen') < order.indexOf('probe'),
    sinConexion: workflow.getNodeConnectionIndexes('guardiaAlternativa', 'resumen', 'main') === undefined,
  };
}

const CASES = {
  A: [[], 'sin datos de ejecución'],
  B: [[[]], 'una ejecución, cero ítems'],
  C: [[['ok']], 'una ejecución, un ítem válido'],
  D: [[['invalido']], 'una ejecución, un ítem inválido'],
  E: [[['a', 'b']], 'una ejecución, dos ítems'],
  F: [[['a'], ['b']], 'dos ejecuciones de un ítem'],
  G: [[['a'], ['b'], ['c']], 'tres ejecuciones de un ítem'],
  H: [[[], ['a']], 'primera vacía, segunda con un ítem'],
  I: [[['a'], []], 'primera con un ítem, segunda vacía'],
  J: [[['a'], ['b', 'c']], 'dos ejecuciones, la última con dos ítems'],
  K: [[['a'], null], 'EXTRA: dos invocaciones, la segunda devuelve null'],
  L: [['throw', ['a']], 'EXTRA: reintento del nodo (retryOnFail)', { retryOnFail: true, maxTries: 3, waitBetweenTries: 0 }],
};

(async () => {
  const v = (p) => require('./node_modules/' + p + '/package.json').version;
  console.log('node', process.version, '|', ['n8n-core', 'n8n-workflow', '@n8n/expression-runtime', 'isolated-vm'].map((p) => p + ' ' + v(p)).join(' | '));
  const results = {};
  for (const engine of ['legacy', 'vm']) {
    if (engine === 'vm') await wf.Expression.initExpressionEngine({ engine: 'vm', bridgeTimeout: 5000, bridgeMemoryLimit: 128, maxCodeCacheSize: 1024, poolSize: 1 });
    console.log('=== motor', wf.Expression.getActiveImplementation(), '===');
    results[engine] = {};
    for (const [id, [steps, label, extra]] of Object.entries(CASES)) {
      const r = await runCase(steps, extra);
      results[engine][id] = r;
      console.log(id, '|', label.padEnd(48), '| reg', r.registradas, '/', r.invocaciones, '| isExec', r.isExecuted, '| runIndex', r.runIndex,
        '| all', String(r.allLength).slice(0, 40), '| actual', r.actual, '| alt', r.alternativa, '| estado', r.status, r.error ? '| ' + r.error : '');
    }
  }
  const f = results.legacy.F;
  console.log('modern $(resumen).runIndex:', f.modernRunIndex, '| $runIndex del evaluador:', f.ownRunIndex, '| guardia tras resumen:', f.guardiaAlFinal, '| sin conexion:', f.sinConexion);
  console.log('legacy == vm:', JSON.stringify(results.legacy) === JSON.stringify(results.vm));
  await wf.Expression.disposeExpressionEngine();
})().catch((e) => { console.error(e.stack.split('\n').slice(0, 12).join('\n')); process.exit(1); });
