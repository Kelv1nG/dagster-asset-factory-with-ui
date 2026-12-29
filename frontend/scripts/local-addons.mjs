import { readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

// Never include private panels in a normal build, even on a developer's machine.
export function selectManifest(checkout, mode, configured) {
  if (configured || mode !== 'dev') return configured;
  const file = join(checkout, 'addons.local.json');
  let content;
  try {
    content = readFileSync(file, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') return undefined;
    throw error;
  }
  let settings;
  try {
    settings = JSON.parse(content.replace(/^\uFEFF/, ''));
  } catch (error) {
    throw new Error('Invalid JSON in ' + file, { cause: error });
  }
  if (typeof settings?.manifest !== 'string' || !settings.manifest.trim()) {
    throw new Error(file + ' requires a non-empty manifest path');
  }
  const path = resolve(checkout, settings.manifest);
  if (!statSync(path, { throwIfNoEntry: false })?.isFile()) {
    throw new Error(file + ': manifest file not found at ' + path);
  }
  return path;
}
