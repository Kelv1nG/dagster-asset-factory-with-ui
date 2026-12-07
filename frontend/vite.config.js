import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export default defineConfig({
  plugins: [svelte(), {
    name: 'offline-api-docs',
    closeBundle() {
      const index = fileURLToPath(new URL('../src/report_workbench/ui_static/index.html', import.meta.url));
      writeFileSync(index, readFileSync(index, 'utf8').replace(/\r\n?/g, '\n'));
      const output = new URL('../src/report_workbench/ui_static/docs-assets/', import.meta.url);
      mkdirSync(output, { recursive: true });
      for (const name of ['swagger-ui-bundle.js', 'swagger-ui.css', 'favicon-32x32.png', 'LICENSE', 'NOTICE', 'swagger-ui-bundle.js.LICENSE.txt']) {
        copyFileSync(
          fileURLToPath(new URL(`./node_modules/swagger-ui-dist/${name}`, import.meta.url)),
          fileURLToPath(new URL(name, output)),
        );
      }
    },
  }],
  build: {
    outDir: '../src/report_workbench/ui_static',
    emptyOutDir: true,
    manifest: true,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8765',
      '/files': 'http://127.0.0.1:8765',
    },
  },
});
