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
// the typefaces (OFL), latin and latin-ext subsets: Schibsted Grotesk for the UI, Source Serif 4 for reading, JetBrains Mono
// for code; served from /vendor/fonts so the app needs no font CDN
mkdirSync(`${out}/fonts`, { recursive: true });
for (const [font, styles] of [['schibsted-grotesk', ['normal']], ['source-serif-4', ['normal', 'italic']], ['jetbrains-mono', ['normal']]]) {
  const dir = `node_modules/@fontsource-variable/${font}`;
  for (const s of ['latin', 'latin-ext']) for (const st of styles)
    cpSync(`${dir}/files/${font}-${s}-wght-${st}.woff2`, `${out}/fonts/${font}-${s}${st === 'italic' ? '-italic' : ''}.woff2`);
  cpSync(`${dir}/LICENSE`, `${out}/fonts/OFL-${font}.txt`);
}
