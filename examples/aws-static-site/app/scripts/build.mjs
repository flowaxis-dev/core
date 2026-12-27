import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename } from 'node:path';
import { build } from 'esbuild';

// The same names as an Angular build: name-HASH.js for the files that index.html loads.
const done = await build({
  entryPoints: ['src/main.js'], bundle: true, minify: true, format: 'esm',
  outdir: 'dist/site/browser', entryNames: '[name]-[hash]', metafile: true,
});
const main = basename(Object.keys(done.metafile.outputs)[0]);
const html = readFileSync('src/index.html', 'utf8');
mkdirSync('dist/site/browser/legal/terms', { recursive: true });
writeFileSync('dist/site/browser/index.csr.html', html.replace('MAIN', main));
writeFileSync('dist/site/browser/legal/terms/index.html', html.replace('MAIN', main).replace('<main></main>', '<main>Terms</main>'));
