import { build } from 'esbuild';
import { cpSync, rmSync, mkdirSync } from 'node:fs';
const out = '../hjernefnutt/static/vendor';
rmSync(out, { recursive: true, force: true }); mkdirSync(out, { recursive: true });
// ESM bundles; code-splitting keeps language-data's per-language parsers and mermaid's diagram types lazy
await build({ entryPoints: { codemirror: 'cm-entry.js', 'force-graph': 'force-graph', mermaid: 'mermaid' },
  bundle: true, splitting: true, format: 'esm', minify: true, outdir: out, chunkNames: 'chunks/[name]-[hash]', legalComments: 'none',
  logLevel: 'info' });
// marked ships no minified browser build since v16: bundle it as a classic script exposing the global `marked`
await build({ entryPoints: { 'marked.min': 'marked' }, bundle: true, format: 'iife', globalName: 'marked', minify: true,
  outdir: out, legalComments: 'none', logLevel: 'info' });
cpSync('node_modules/dompurify/dist/purify.min.js', `${out}/purify.min.js`);
cpSync('node_modules/@highlightjs/cdn-assets/highlight.min.js', `${out}/highlight.min.js`);
// the UI typeface (OFL), latin and latin-ext subsets; served from /vendor/fonts so the app needs no font CDN
mkdirSync(`${out}/fonts`, { recursive: true });
for (const s of ['latin', 'latin-ext'])
  cpSync(`node_modules/@fontsource-variable/schibsted-grotesk/files/schibsted-grotesk-${s}-wght-normal.woff2`, `${out}/fonts/schibsted-grotesk-${s}.woff2`);
cpSync('node_modules/@fontsource-variable/schibsted-grotesk/LICENSE', `${out}/fonts/OFL.txt`);
