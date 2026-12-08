import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULT_PANELS, clampSize, loadPanels, savePanels } from '../src/lib/panels.js';

test('panel sizes default safely and restore only valid numeric preferences', () => {
  assert.deepEqual(loadPanels({ getItem: () => null }), DEFAULT_PANELS);
  assert.deepEqual(loadPanels({ getItem: () => '{broken' }), DEFAULT_PANELS);
  assert.deepEqual(loadPanels({ getItem: () => '{"settingsWidth":390,"activityHeight":320}' }), {
    settingsWidth: 390, activityHeight: 320, canvasHeight: 520,
  });
  assert.deepEqual(loadPanels({ getItem: () => '{"settingsWidth":390,"activityHeight":320,"canvasHeight":2450}' }), {
    settingsWidth: 390, activityHeight: 320, canvasHeight: 2450,
  });
  assert.deepEqual(loadPanels({ getItem: () => '{"settingsWidth":"bad","activityHeight":-10}' }), {
    settingsWidth: DEFAULT_PANELS.settingsWidth, activityHeight: 160, canvasHeight: 520,
  });
  assert.equal(clampSize(100, 240, 500), 240);
  assert.equal(clampSize(1000, 240, 500), 500);
});

test('resizing preferences persist without requiring browser storage', () => {
  let saved;
  savePanels({ settingsWidth: 360, activityHeight: 280, canvasHeight: 2450 }, {
    setItem: (key, value) => { saved = [key, JSON.parse(value)]; },
  });
  assert.deepEqual(saved, ['workbench-panels', { settingsWidth: 360, activityHeight: 280, canvasHeight: 2450 }]);
  const denied = {
    getItem() { throw new Error('disabled'); },
    setItem() { throw new Error('disabled'); },
  };
  assert.deepEqual(loadPanels(denied), DEFAULT_PANELS);
  assert.doesNotThrow(() => savePanels(DEFAULT_PANELS, denied));
});
