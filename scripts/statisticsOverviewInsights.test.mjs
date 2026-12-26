// The Books overview renders the reading insights the server sends in its
// model: finished books with their change, a note for undated completions and
// the series panel. Renders the real StatisticsMediaTypeOverview with react-dom
// over a minimal DOM, the same way the shared Statistics mount does.
import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts', 'test-support');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'statistics-overview-insights-'));
  const entry = join(dir, 'entry.jsx');
  await writeFile(entry, `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { StatisticsMediaTypeOverview } from ${JSON.stringify(join(root, 'frontend/ui/StatisticsSections.jsx'))};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')],
    resolveExtensions: ['.native.jsx', '.native.js', '.jsx', '.js', '.mjs'],
    alias: {
      'react-native': join(support, 'reactNativeStub.mjs'),
      'react-native-svg': join(support, 'reactNativeSvgStub.mjs'),
      '@react-native-masked-view/masked-view': join(support, 'maskedViewStub.mjs'),
      'expo-image': join(support, 'expoImageStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"' },
    logLevel: 'error',
  });
  const mod = await import(pathToFileURL(outfile).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}

const doc = installFakeDom();
const { React, act, createRoot, StatisticsMediaTypeOverview } = await load();
const tick = () => new Promise(done => setTimeout(done, 10));

const bookModel = {
  id: 'book',
  typeValue: 'book',
  typeLabel: 'Books',
  title: 'Activity Overview',
  rangeLabel: '2025',
  note: '1 completed book without an end date counts in all-time totals only.',
  facts: [
    { key: 'book-finished', label: 'Books Finished', value: '3', copy: 'vs previous period: +1' },
    { key: 'book-pages', label: 'Pages in Finished Books', value: '910', copy: 'vs previous period: +300' },
  ],
  charts: [],
  panels: [
    {
      key: 'book-series',
      title: 'Series',
      items: [{ key: 'series:Saga', title: 'Saga', subtitle: '2 books', href: '', image: '' }],
    },
  ],
};

test('book overview shows the finished count, its change and a series row', async () => {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const view = createRoot(container);
  await act(async () => {
    view.render(React.createElement(StatisticsMediaTypeOverview, { model: bookModel, palette: {} }));
    await tick();
  });
  const text = container.textContent;
  assert.match(text, /Books Finished/);
  assert.match(text, /vs previous period: \+1/);
  assert.match(text, /Pages in Finished Books/);
  assert.match(text, /Saga/);
  assert.match(text, /2 books/);
  assert.match(text, /without an end date counts in all-time totals only/);
  await act(async () => view.unmount());
});
