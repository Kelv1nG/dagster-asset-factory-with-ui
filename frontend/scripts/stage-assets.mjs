import { copyFileSync, cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export function stageAssets(output, staticRoot) {
  const browser = new URL('browser/', output);
  const assets = new URL('assets/', staticRoot);
  const apiDocs = new URL('docs-assets/', staticRoot);
  const swagger = new URL('../node_modules/swagger-ui-dist/', import.meta.url);

  const index = readFileSync(new URL('index.html', browser), 'utf8');
  const files = readdirSync(browser, { withFileTypes: true })
    .filter((entry) => entry.isFile() && /\.(?:js|css)$/.test(entry.name))
    .map((entry) => entry.name);
  if (!files.some((file) => file.startsWith('main-') && file.endsWith('.js'))) {
    throw new Error('Angular did not emit the Workbench entry bundle');
  }
  mkdirSync(fileURLToPath(assets), { recursive: true });
  mkdirSync(fileURLToPath(apiDocs), { recursive: true });
  for (const file of files) copyFileSync(new URL(file, browser), new URL(file, assets));
  const media = new URL('media/', browser);
  if (existsSync(media)) cpSync(media, new URL('media/', assets), { recursive: true });
  for (const file of [
    'swagger-ui-bundle.js',
    'swagger-ui.css',
    'favicon-32x32.png',
    'LICENSE',
    'NOTICE',
    'swagger-ui-bundle.js.LICENSE.txt',
  ]) {
    copyFileSync(new URL(file, swagger), new URL(file, apiDocs));
  }
  copyFileSync(
    new URL('3rdpartylicenses.txt', output),
    new URL('frontend-licenses.txt', staticRoot),
  );

  writeFileSync(
    new URL('index.html', staticRoot),
    index.replace(/((?:href|src)=")([^"\/]+\.(?:js|css))"/g, '$1/assets/$2"'),
  );
  for (const entry of readdirSync(assets, { withFileTypes: true })) {
    if (
      entry.isFile() &&
      /^(?:main|polyfills|styles|chunk|index)-[\w-]+\.(?:js|css)$/.test(entry.name) &&
      !files.includes(entry.name)
    ) {
      rmSync(new URL(entry.name, assets));
    }
  }
  rmSync(new URL('.vite/manifest.json', staticRoot), { force: true });
}
