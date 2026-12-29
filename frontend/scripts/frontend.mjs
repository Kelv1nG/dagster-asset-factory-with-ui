import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import {
  existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync,
} from 'node:fs';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { stageAssets } from './stage-assets.mjs';
import { selectManifest } from './local-addons.mjs';

const frontend = fileURLToPath(new URL('../', import.meta.url));
const checkout = resolve(frontend, '..');
const mode = process.argv[2];
if (mode !== 'dev' && mode !== 'build') throw new Error('Expected dev or build');

function contained(root, path) {
  const name = relative(root, path);
  return name !== '..' && !name.startsWith('..' + sep) && !isAbsolute(name);
}

function modulePath(path) {
  const name = path.replaceAll(sep, '/').slice(0, -3);
  return name.startsWith('.') ? name : './' + name;
}

function register(configured, output) {
  mkdirSync(output, { recursive: true });
  let digest = null;
  const imports = [];
  const panels = [];
  if (configured) {
    if (!isAbsolute(configured)) throw new Error('WORKBENCH_ADDONS_CONFIG must be an absolute file path');
    const manifest = realpathSync(configured);
    const root = dirname(manifest);
    const bytes = readFileSync(manifest);
    const settings = JSON.parse(bytes);
    if (settings.version !== 1 || !Array.isArray(settings.addons)) {
      throw new Error('Invalid workplace add-ons manifest');
    }
    digest = createHash('sha256').update(bytes).digest('hex');
    if (process.env.WORKBENCH_ADDONS_SHA256 && process.env.WORKBENCH_ADDONS_SHA256 !== digest) {
      throw new Error('The workplace add-ons manifest changed before the Angular build.');
    }
    let sourceRoot = root;
    if (isAbsolute(relative(output, root))) {
      sourceRoot = join(output, 'source-' + createHash('sha256').update(root).digest('hex').slice(0, 16));
      if (!existsSync(sourceRoot)) symlinkSync(root, sourceRoot, 'junction');
      if (realpathSync(sourceRoot) !== root) throw new Error('The Angular add-on source link was redirected');
    }
    const ids = new Set();
    for (const addon of settings.addons) {
      if (typeof addon.id !== 'string' || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(addon.id)
        || ids.has(addon.id.toLowerCase()) || addon.id === '__proto__') {
        throw new Error('Invalid or duplicate workplace add-on ID: ' + addon.id);
      }
      ids.add(addon.id.toLowerCase());
      if (addon.panel === undefined || addon.panel === null) continue;
      const { entry, export: symbol } = addon.panel;
      if (typeof symbol !== 'string' || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(symbol)
        || typeof entry !== 'string' || isAbsolute(entry) || !entry.endsWith('.ts')) {
        throw new Error('Invalid Angular panel registration for ' + addon.id);
      }
      let file;
      try {
        file = realpathSync(resolve(root, entry));
      } catch (error) {
        throw new Error('Could not read the Angular panel for ' + addon.id, { cause: error });
      }
      if (!contained(root, file)) throw new Error('Angular panel escapes the manifest folder: ' + addon.id);
      const alias = 'Panel' + imports.length;
      const input = join(sourceRoot, relative(root, file));
      const specifier = modulePath(relative(output, input));
      imports.push('import { ' + symbol + ' as ' + alias + ' } from ' + JSON.stringify(specifier) + ';');
      panels.push('  ' + JSON.stringify(addon.id) + ': ' + alias + ',');
    }
  }
  writeFileSync(join(output, 'tsconfig.json'), JSON.stringify({
    extends: relative(output, join(frontend, 'tsconfig.json')).replaceAll(sep, '/'),
    compilerOptions: {
      paths: {
        '@angular/*': [relative(output, join(frontend, 'node_modules/@angular/*')).replaceAll(sep, '/')],
        '@workbench/addon-registry': ['./registry.ts'],
      },
    },
  }));
  writeFileSync(join(output, 'registry.ts'), [
    '// Generated from the selected workplace manifest.',
    "import type { Type } from '@angular/core';",
    ...imports,
    '',
    'export const manifestDigest: string | null = ' + JSON.stringify(digest) + ';',
    'export const panels: Readonly<Record<string, Type<any>>> = {',
    ...panels,
    '};',
    '',
  ].join('\n'));
}

const manifest = selectManifest(checkout, mode, process.env.WORKBENCH_ADDONS_CONFIG);
const cli = join(frontend, 'node_modules/@angular/cli/bin/ng.js');
const env = manifest ? { ...process.env, CI: 'true' } : process.env;
function run(args) {
  const child = spawnSync(process.execPath, [cli, ...args, ...process.argv.slice(3)], {
    cwd: frontend, stdio: 'inherit', env,
  });
  if (child.error) throw child.error;
  if (child.status !== 0) process.exitCode = child.status ?? 1;
  return child.status === 0;
}

function checkStaticRoot() {
  const requested = process.env.WORKBENCH_ADDONS_STATIC_ROOT;
  if (!requested || !isAbsolute(requested)) {
    throw new Error('Set WORKBENCH_ADDONS_STATIC_ROOT to an absolute staging directory outside Workbench.');
  }
  const path = resolve(requested);
  if (contained(checkout, path)) throw new Error('Workplace UI staging must be outside the core checkout.');
  let ancestor = path;
  while (!existsSync(ancestor)) ancestor = dirname(ancestor);
  const anchored = resolve(realpathSync(ancestor), relative(ancestor, path));
  if (contained(realpathSync(checkout), anchored)) {
    throw new Error('Workplace UI staging redirects into the core checkout.');
  }
  mkdirSync(path, { recursive: true });
  return realpathSync(path);
}

const registryRoot = join(frontend, '.angular/addons');
if (mode === 'dev') {
  const args = ['serve', '--host', '127.0.0.1'];
  if (manifest) {
    register(manifest, join(registryRoot, 'dev'));
    args.push('--build-target', 'workbench:build:development,workplace');
  }
  run(args);
} else if (manifest) {
  const staticRoot = checkStaticRoot();
  mkdirSync(registryRoot, { recursive: true });
  const registry = mkdtempSync(join(registryRoot, 'build-'));
  const temporary = mkdtempSync(join(staticRoot, '.angular-build-'));
  try {
    register(manifest, registry);
    if (run([
      'build', '--output-path', temporary,
      '--ts-config', relative(frontend, join(registry, 'tsconfig.json')).replaceAll(sep, '/'),
      '--deploy-url', '/assets/',
    ])) {
      stageAssets(pathToFileURL(temporary + sep), pathToFileURL(staticRoot + sep));
    }
  } finally {
    if (dirname(registry) === registryRoot && basename(registry).startsWith('build-')) {
      rmSync(registry, { recursive: true, force: true });
    }
    if (dirname(temporary) === staticRoot && basename(temporary).startsWith('.angular-build-')) {
      rmSync(temporary, { recursive: true, force: true });
    }
  }
} else {
  if (run(['build'])) {
    stageAssets(new URL('../dist/workbench/', import.meta.url),
      new URL('../../src/report_workbench/ui_static/', import.meta.url));
  }
}
