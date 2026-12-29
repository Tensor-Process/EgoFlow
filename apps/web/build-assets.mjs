import { build } from 'esbuild';
import { rm, mkdir, copyFile, readFile, writeFile } from 'node:fs/promises';
await mkdir(new URL('./dist/', import.meta.url), { recursive: true });
// Keep the locale runtime and dictionaries behind the existing HTTP asset
// allowlist. All workspaces share this single module, including lazy imports.
await build({
  entryPoints: ['src/shared/format.ts'],
  outfile: 'dist/shared/format.js',
  bundle: true,
  format: 'esm',
  target: 'es2022',
  charset: 'utf8',
});
// The bundled entry above replaces the standalone compiler outputs.
await rm(new URL('./dist/i18n/', import.meta.url), { recursive: true, force: true });
for (const name of [
  'index.html',
  'style.css',
  'gallery.css',
  'versioning.css',
  'export.css',
  'sample-preview.css',
  'timeline.css',
  'cleaning-tasks.css',
  'hand-annotation-tasks.css',
  'semantic-caption-tasks.css',
  'model-runtime.css',
]) {
  await copyFile(
    new URL(`./src/${name}`, import.meta.url),
    new URL(`./dist/${name}`, import.meta.url),
  );
}
await copyFile(
  new URL('./src/assets/egoflow-logo-blue.svg', import.meta.url),
  new URL('./dist/egoflow-logo.svg', import.meta.url),
);

// Keep the player sprite local and ship only the symbols used in the workbench.
const icons = [
  'arrow-left',
  'arrow-right',
  'arrow-clockwise',
  'database',
  'folder',
  'file-earmark-text',
  'circle',
  'chevron-left',
  'chevron-right',
  'chevron-down',
  'clock',
  'play-btn',
  'download',
  'diagram-2',
  'box',
  'pause-fill',
  'play-fill',
  'volume-mute',
  'volume-up',
  'fullscreen',
  'fullscreen-exit',
  'bar-chart-fill',
  'skip-start-fill',
  'skip-end-fill',
  'pencil',
  'trash3',
  'plus',
  'dash',
  'scissors',
  'film',
  'camera-video',
  'hdd-stack',
  'translate',
  'clipboard-check',
  'robot',
  'display',
  'check-circle',
  'pause-circle',
  'stop-circle',
  'check-circle-fill',
  'clock-history',
  'folder2-open',
  'file-earmark-zip',
  'exclamation-triangle-fill',
  'box-arrow-up',
  'info-circle',
  'x-lg',
  'layers',
  'tag',
  'list-ul',
  'repeat',
  'arrow-counterclockwise',
  'caret-down-fill',
  'arrows-angle-expand',
  'check2',
  'arrow-repeat',
];
const bootstrap = new URL('./node_modules/bootstrap-icons/', import.meta.url);
const sprite = await readFile(new URL('bootstrap-icons.svg', bootstrap), 'utf8');
const license = await readFile(new URL('LICENSE', bootstrap), 'utf8');
const symbols = icons.map((name) => {
  const symbol = sprite.match(new RegExp('<symbol [^>]*id="' + name + '">.*?</symbol>', 's'));
  if (!symbol) throw new Error('Missing Bootstrap icon: ' + name);
  return symbol[0];
});
await writeFile(
  new URL('./dist/player-icons.svg', import.meta.url),
  `<svg xmlns="http://www.w3.org/2000/svg"><!--${license}-->${symbols.join('')}</svg>`,
);
