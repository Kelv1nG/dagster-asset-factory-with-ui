import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { selectManifest } from '../scripts/local-addons.mjs';

test('only development uses the checkout manifest and explicit configuration wins', t => {
  const root = mkdtempSync(join(tmpdir(), 'workbench-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const checkout = join(root, 'checkout');
  mkdirSync(checkout);
  const local = join(checkout, 'addons.local.json');
  assert.equal(selectManifest(checkout, 'dev'), undefined);
  const plugin = join(root, 'private plugin');
  mkdirSync(plugin);
  const manifest = join(plugin, 'addons.json');
  writeFileSync(local, '\uFEFF' + JSON.stringify({ manifest: '../private plugin/addons.json', packages: [] }));
  assert.throws(() => selectManifest(checkout, 'dev'), /addons.json/);
  writeFileSync(manifest, '{}');
  assert.equal(selectManifest(checkout, 'dev'), manifest);
  writeFileSync(local, 'invalid');
  assert.throws(() => selectManifest(checkout, 'dev'), /addons.local.json/);
  assert.equal(selectManifest(checkout, 'dev', manifest), manifest);
  assert.equal(selectManifest(checkout, 'build'), undefined);
  assert.equal(selectManifest(checkout, 'build', manifest), manifest);
});
