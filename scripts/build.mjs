import { cp, mkdir, rm, readFile, writeFile, readdir } from 'node:fs/promises';
await rm(new URL('../dist', import.meta.url), { recursive: true, force: true });
await mkdir(new URL('../dist', import.meta.url), { recursive: true });
await cp(new URL('../web_v3', import.meta.url), new URL('../dist', import.meta.url), { recursive: true });
console.log('Built static frontend in dist/');

// Dependency order for this small, fixed ES-module graph. Keep the normal
// modules for development; provide a self-contained offline demo for delivery.
const root = new URL('../web_v3/', import.meta.url);
let html = await readFile(new URL('index.html', root), 'utf8');
const css = await readFile(new URL('styles.css', root), 'utf8');
const config = await readFile(new URL('config.js', root), 'utf8');
let bundle = '';
for (const name of ['sample', 'api', 'render', 'app']) {
  const source = await readFile(new URL(`js/${name}.js`, root), 'utf8');
  bundle += source.replace(/^import .*;\r?\n/gm, '').replace(/^export /gm, '') + '\n';
}
html = html.replace('<link rel="stylesheet" href="styles.css">', () => `<style>${css}</style>`)
  .replace('<script src="config.js"></script>', () => `<script>${config}</script>`)
  .replace('<script type="module" src="js/app.js"></script>', () => `<script defer>document.addEventListener('DOMContentLoaded', () => {\n${bundle}\n});</script>`);
for (const file of await readdir(new URL('assets/', root))) {
  if (!file.endsWith('.png')) continue;
  const bytes = await readFile(new URL(`assets/${file}`, root));
  html = html.replaceAll(`assets/${file}`, `data:image/png;base64,${bytes.toString('base64')}`);
}
const font = await readFile(new URL('fonts/LXGWWenKaiScreen.ttf', root));
html = html.replaceAll('fonts/LXGWWenKaiScreen.ttf', `data:font/ttf;base64,${font.toString('base64')}`);
await writeFile(new URL('../dist/mianjin-preview.html', import.meta.url), html);
console.log('Built self-contained dist/mianjin-preview.html');
