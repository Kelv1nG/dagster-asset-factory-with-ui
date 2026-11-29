import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loadTheme, setTheme, toggleTheme } from '../src/lib/theme.js';

test('dark is the default and a saved light preference is restored', () => {
  assert.equal(loadTheme({ getItem: () => null }), 'dark');
  assert.equal(loadTheme({ getItem: () => 'light' }), 'light');
  assert.equal(loadTheme({ getItem: () => 'invalid' }), 'dark');
});

test('changing theme updates the document and persists the choice', () => {
  const saved = new Map();
  const storage = { setItem: (key, value) => saved.set(key, value) };
  const root = { dataset: {} };
  setTheme('light', root, storage);
  assert.equal(root.dataset.theme, 'light');
  assert.equal(saved.get('workbench-theme'), 'light');
  assert.equal(toggleTheme('light'), 'dark');
});

test('restricted browser storage does not prevent using themes', () => {
  const storage = {
    getItem() { throw new Error('Storage disabled'); },
    setItem() { throw new Error('Storage disabled'); },
  };
  const root = { dataset: {} };
  assert.equal(loadTheme(storage), 'dark');
  assert.doesNotThrow(() => setTheme('light', root, storage));
  assert.equal(root.dataset.theme, 'light');
});

test('a browser that denies access to localStorage still supports theme changes', () => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    get() { throw new Error('Storage access denied'); },
  });
  try {
    assert.equal(loadTheme(), 'dark');
    const root = { dataset: {} };
    assert.doesNotThrow(() => setTheme('light', root));
    assert.equal(root.dataset.theme, 'light');
  } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else delete globalThis.localStorage;
  }
});
