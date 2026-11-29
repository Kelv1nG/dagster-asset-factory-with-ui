import { test } from 'node:test';
import assert from 'node:assert/strict';
import { connect, disconnect, edgesFor, layoutFor, nodesFor, removeNode } from '../src/lib/graph.mjs';

const sample = () => ({ sources: { workbook: { path: 'source.xlsx' } }, steps: {
  raw: { type: 'excel_table', source: 'workbook' },
  products: { type: 'excel_table', source: 'workbook' },
  summary: { type: 'dbt_table', depends_on: ['raw'] },
  report: { type: 'excel_report', depends_on: ['summary'] },
} });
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
  assert.throws(() => connect(config, 'source:workbook', 'summary'), /Excel table/);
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
