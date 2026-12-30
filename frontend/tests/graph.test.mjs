import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as graph from '../src/lib/graph.mjs';

import { nodeTypes } from './types.mjs';
const registry = nodeTypes([
  { id: 'data', output_types: ['json'] },
  { id: 'sheet', output_types: ['xls', 'xlsx'] },
  { id: 'normalize', input_types: ['xls', 'xlsx'], output_types: ['xlsx'] },
  { id: 'consume', input_types: ['xlsx'] },
  { id: 'parse', input_types: ['json'], output_types: ['json'] },
]);
test('checks follow renamed steps and cannot be orphaned by deletion', () => {
  const config = sample();
  config.checks = { summary: { totals: { sql: 'select * from inputs.sales' } } };
  const before = graph.edgesFor(config);
  graph.renameNode(config, 'raw', 'data');
  graph.renameNode(config, 'summary', 'totals');
  assert.deepEqual(config.checks.totals.totals, {sql: 'select * from inputs.sales'});
  assert.equal(graph.edgesFor(config).length, before.length);
  assert.throws(() => graph.removeNode(config, 'data', {'totals:totals': ['data']}), /totals/);
  graph.removeNode(config, 'totals');
  assert.equal(config.checks?.totals, undefined);
});

const connect = (config, source, target) => graph.connect(config, source, target, registry);
const { disconnect, edgesFor, layoutFor, nodesFor, removeNode } = graph;

const sample = () => ({ sources: { workbook: { path: 'source.xlsx' } }, steps: {
  raw: { type: 'excel_table', source: 'workbook' },
  products: { type: 'excel_table', source: 'workbook' },
  summary: { type: 'dbt_table', depends_on: ['raw'] },
  report: { type: 'excel_report', depends_on: ['summary'] },
} });

test('node actions share workflow stages and keep network detection independent', () => {
  assert.deepEqual(Object.fromEntries(Object.entries(graph.TYPES).map(([key, value]) => [key, [value.label, value.category]])), {
    source: ['Workbook source', 'Sources'],
    excel_table: ['Import workbook data', 'Extraction'],
    email_table: ['Import email table', 'Extraction'],
    json_table: ['JSON Table', 'Extraction'],
    dbt_table: ['Transform with SQL', 'Processing'],
    excel_report: ['Build Excel report', 'Reports'],
  });
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: String.raw`\\server\share\book.xlsx` } }), true);
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: '//server/share/book.xlsx' } }), true);
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: String.raw`\\?\UNC\server\share\book.xlsx` } }), true);
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: String.raw`\\?\C:\book.xlsx` } }), false);
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: String.raw`\\.\C:\book.xlsx` } }), false);
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: 'Z:\\book.xlsx' } }), false);
  assert.equal(graph.isNetworkSource({ type: 'source', settings: { path: 'source.xlsx' } }), false);
  assert.equal(graph.isNetworkSource({ type: 'excel_table', settings: { source_path: String.raw`\\server\share\book.xlsx` } }), false);
});

test('API sources and JSON add-ons feed JSON tables, SQL and reports', () => {
  const config = sample();
  config.steps.orders = { type: 'json_table' };
  config.sources.feed = { api: { url: 'https://example.test/orders' } };
  config.sources.other = { addon: { id: 'data' } };
  assert.throws(() => connect(config, 'raw', 'orders'), /accepts/);
  assert.throws(() => connect(config, 'source:feed', 'raw'), /accepts/);
  connect(config, 'source:other', 'orders');
  connect(config, 'source:feed', 'orders');
  graph.renameNode(config, 'source:feed', 'sales');
  assert.deepEqual(config.sources.sales, { api: { url: 'https://example.test/orders' } });
  assert.deepEqual(config.steps.orders.depends_on, ['source:sales']);
  connect(config, 'orders', 'summary');
  connect(config, 'orders', 'report');
  assert.deepEqual(config.steps.summary.depends_on, ['raw', 'orders']);
  assert.deepEqual(config.steps.report.depends_on, ['summary', 'orders']);
});

test('email import switches a single mail parent and feeds SQL', () => {
  const config = sample();
  config.sources.first = { outlook: {} };
  config.sources.second = { outlook: {} };
  config.steps.body = { type: 'email_table' };
  connect(config, 'source:first', 'body');
  connect(config, 'source:second', 'body');
  assert.deepEqual(config.steps.body.depends_on, ['source:second']);
  assert.throws(() => connect(config, 'source:workbook', 'body'), /mail/);
  connect(config, 'body', 'summary');
  assert.deepEqual(config.steps.summary.depends_on, ['raw', 'body']);
});
test('source connections use the consumer formats and preserve incompatible graphs', () => {
  const config = sample();
  config.sources.data = { addon: { id: 'data', settings: {} } };
  config.sources.book = { addon: { id: 'sheet', settings: {} } };
  const before = structuredClone(config);
  assert.throws(() => connect(config, 'source:data', 'raw'), /json.*xls, xlsx/);
  assert.throws(() => connect(config, 'source:book', 'summary'));
  assert.deepEqual(config, before);
  connect(config, 'source:book', 'raw');
  assert.equal(config.steps.raw.source, 'book');
  graph.renameNode(config, 'source:book', 'new_book');
  assert.equal(config.steps.raw.source, 'new_book');
  assert.equal(config.sources.new_book.filename_mode, undefined);
});

test('all edges use declared types, including processor outputs and a partial overlap', () => {
  const config = sample();
  config.sources.data = { addon: { id: 'data' } };
  config.sources.book = { addon: { id: 'sheet' } };
  Object.assign(config.steps, {
    normalize: { type: 'normalize' }, consume: { type: 'consume' }, parse: { type: 'parse' },
  });
  connect(config, 'source:book', 'normalize');
  connect(config, 'normalize', 'consume');
  connect(config, 'source:book', 'consume');
  connect(config, 'source:data', 'parse');
  connect(config, 'normalize', 'raw');
  assert.equal(config.steps.raw.source, undefined);
  assert.deepEqual(config.steps.raw.depends_on, ['normalize']);
  assert.deepEqual(config.steps.normalize.depends_on, ['source:book']);
  assert.deepEqual(config.steps.consume.depends_on, ['normalize', 'source:book']);
  assert.deepEqual(config.steps.parse.depends_on, ['source:data']);
  graph.validateConnections(config, registry);
  const before = structuredClone(config);
  assert.throws(() => connect(config, 'parse', 'normalize'), /json.*xls, xlsx/);
  assert.throws(() => connect(config, 'source:data', 'raw'), /json.*xls, xlsx/);
  assert.deepEqual(config, before);
  config.steps.normalize.depends_on.push('parse');
  assert.throws(() => graph.validateConnections(config, registry), /json.*xls, xlsx/);
});

test('connections support branches and joins and prevent cycles without changing the graph', () => {
  const config = sample();
  connect(config, 'products', 'summary');
  assert.deepEqual(config.steps.summary.depends_on, ['raw', 'products']);
  const before = structuredClone(config);
  assert.throws(() => connect(config, 'report', 'raw'), /cycle/);
  assert.deepEqual(config, before);
  assert.throws(() => connect(config, 'raw', 'raw'), /itself/);
  connect(config, 'products', 'summary');
  assert.equal(config.steps.summary.depends_on.length, 2);
});
test('workbook connections update the source reference and only target extraction nodes', () => {
  const config = sample();
  config.steps.raw.source_path = 'old.xlsx';
  connect(config, 'source:workbook', 'raw');
  assert.equal(config.steps.raw.source, 'workbook');
  assert.equal(config.steps.raw.source_path, undefined);
  assert.throws(() => connect(config, 'source:workbook', 'summary'), /xlsx.*duckdb/);
  disconnect(config, 'source:workbook', 'raw');
  assert.equal(config.steps.raw.source, undefined);
});
test('layout follows dependency levels and removal cleans dependent connections', () => {
  const config = sample(), layout = layoutFor(config);
  assert.equal(nodesFor(config).length, 5);
  assert.ok(layout.raw.x < layout.summary.x && layout.summary.x < layout.report.x);
  assert.notEqual(layout.raw.y, layout.products.y);
  removeNode(config, 'summary');
  assert.deepEqual(config.steps.report.depends_on, []);
  assert.ok(!edgesFor(config).some(e => e.source === 'summary' || e.target === 'summary'));
});

test('arrange groups stages even with independent nodes, unequal branches and a direct report', () => {
  const config = sample();
  config.sources.feed = { api: {} };
  config.sources.inbox = { outlook: {} };
  config.sources.file = { attachment: { mail: 'inbox' } };
  Object.assign(config.steps, {
    late: { type: 'excel_table', source: 'file' },
    api: { type: 'json_table', depends_on: ['source:feed'] },
    direct: { type: 'excel_report', depends_on: ['api'] },
    total: { type: 'dbt_table', depends_on: ['summary'] },
    custom: { type: 'normalize' },
  });
  const positions = layoutFor(config);
  const bands = graph.stageBands(nodesFor(config), positions);
  assert.deepEqual(bands.map(b => [b.stage, b.count]), [['Sources', 4], ['Extraction', 4], ['Processing', 3], ['Reports', 2]]);
  for (const { source, target } of edgesFor(config)) assert.ok(positions[source].x < positions[target].x);
  assert.ok(positions.late.x < positions.custom.x);
  assert.ok(positions.total.x < positions.direct.x);
  assert.equal(positions.direct.x, positions.report.x);
  assert.ok(bands[1].left > positions['source:file'].x + graph.NODE_WIDTH && bands[1].left < positions.api.x);
  assert.equal(positions.api.x, positions.raw.x);
  assert.ok(bands[2].left > positions.late.x + graph.NODE_WIDTH && bands[2].left < positions.summary.x);
  assert.deepEqual(layoutFor(config), positions);
});

test('a direct workbook import can feed a report without separate source or processing stages', () => {
  const config = { steps: {
    orders: { type: 'excel_table', source_path: 'orders.xlsx' },
    report: { type: 'excel_report', depends_on: ['orders'] },
  } };
  const before = structuredClone(config);
  const positions = layoutFor(config);
  const bands = graph.stageBands(nodesFor(config), positions);
  assert.deepEqual(bands.map(b => b.stage), ['Extraction', 'Reports']);
  assert.ok(positions.orders.x < positions.report.x);
  assert.deepEqual(config, before);
});

test('layout preserves manual coordinates and leaves room for checks when placing another node', () => {
  const config = sample();
  const saved = layoutFor(config);
  saved.products = { x: saved.raw.x + 12, y: saved.raw.y + 160 };
  config.steps.more = { type: 'excel_table', source: 'workbook' };
  const positions = layoutFor(config, saved);
  for (const id of Object.keys(saved)) assert.deepEqual(positions[id], saved[id]);
  for (const id of ['raw', 'products']) assert.ok(Math.abs(positions[id].y - positions.more.y) >= 145);
  positions.report = { x: positions.raw.x, y: 830 };
  assert.ok(graph.stageBands(nodesFor(config), positions).every(b => b.left === null));
});

test('re-importing a processor workbook respects dependencies and skips empty stages', () => {
  const config = { steps: {
    toString: { type: 'normalize' },
    rows: { type: 'excel_table', depends_on: ['toString'] },
  } };
  const positions = layoutFor(config);
  assert.ok(positions.toString.x < positions.rows.x);
  assert.deepEqual(graph.stageBands(nodesFor(config), positions).map(b => b.stage), ['Extraction', 'Processing']);
  assert.deepEqual(graph.stageBands([], {}), []);
});

test('a direct report connection bypasses intermediate cards and their checks', () => {
  const config = sample();
  config.steps.report.depends_on.push('raw', 'products');
  const positions = layoutFor(config);
  const direct = source => graph.dependencyPath({ source, target: 'report' }, positions);
  const lane = source => Number(direct(source).match(/ (\d+) H /)[1]);
  assert.ok(lane('raw') < positions.summary.y);
  assert.ok(lane('products') > positions.summary.y + 139);
  assert.doesNotMatch(direct('summary'), / H /);
});

test('renaming a workbook preserves its saved filename and rewrites table sources', () => {
  assert.equal(typeof graph.renameNode, 'function');
  const config = sample();
  const renamed = graph.renameNode(config, 'source:workbook', 'incoming');
  assert.equal(renamed, 'source:incoming');
  assert.deepEqual(Object.keys(config.sources), ['incoming']);
  assert.deepEqual(config.sources.incoming, {
    path: 'source.xlsx', filename_mode: 'custom', output_filename: 'workbook.xlsx',
  });
  assert.equal(config.steps.raw.source, 'incoming');
  assert.equal(config.steps.products.source, 'incoming');
  assert.ok(edgesFor(config).some((edge) => edge.source === 'source:incoming' && edge.target === 'raw'));
});

test('renaming a processing asset rewrites dependencies without changing its settings', () => {
  assert.equal(typeof graph.renameNode, 'function');
  const config = sample();
  config.steps.summary.dbt_model = 'summary';
  const renamed = graph.renameNode(config, 'summary', 'regional_summary');
  assert.equal(renamed, 'regional_summary');
  assert.deepEqual(Object.keys(config.steps), ['raw', 'products', 'regional_summary', 'report']);
  assert.equal(config.steps.regional_summary.dbt_model, 'summary');
  assert.deepEqual(config.steps.report.depends_on, ['regional_summary']);
});

test('Excel table and report asset renames keep their data and output settings', () => {
  const config = sample();
  config.steps.raw.target_table = 'inputs.sales';
  config.steps.report.output_filename = 'monthly_sales.xlsx';
  graph.renameNode(config, 'raw', 'sales_rows');
  graph.renameNode(config, 'report', 'final_report');
  assert.equal(config.steps.sales_rows.target_table, 'inputs.sales');
  assert.deepEqual(config.steps.summary.depends_on, ['sales_rows']);
  assert.equal(config.steps.final_report.output_filename, 'monthly_sales.xlsx');
});

test('invalid and duplicate renames leave the graph unchanged', () => {
  assert.equal(typeof graph.renameNode, 'function');
  const config = sample();
  const before = structuredClone(config);
  for (const name of ['bad-name', 'RAW', 'workbook', '']) {
    assert.throws(() => graph.renameNode(config, 'summary', name));
    assert.deepEqual(config, before);
  }
  assert.equal(graph.renameNode(config, 'summary', 'summary'), 'summary');
  assert.deepEqual(config, before);
});

test('changing scope asks before moving connected nodes', () => {
  const config = { variants: ['A','B'], sources: { file: { path: 'file.xlsx' } }, steps: {
    raw: { type: 'excel_table', source: 'file' },
    sql: { type: 'dbt_table', depends_on: ['raw'] },
    output: { type: 'excel_report', depends_on: ['sql'] },
  }};
  assert.equal(graph.changeScope(config, 'sql', true, () => false), false);
  assert.equal(config.steps.sql.scope, undefined);
  assert.equal(graph.changeScope(config, 'sql', true, () => true), true);
  assert.equal(config.sources.file.scope, 'shared');
  assert.equal(config.steps.raw.scope, 'shared');
  assert.equal(config.steps.output.scope, undefined);
  assert.equal(graph.changeScope(config, 'source:file', false, () => false), false);
  assert.equal(config.steps.sql.scope, 'shared');
  graph.changeScope(config, 'source:file', false, () => true);
  assert.equal(config.steps.sql.scope, undefined);
});
