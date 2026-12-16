// A related series book shows its number on the cover, in the corner the status chip leaves free.
// Renders the real web MediaCard with react-dom over the minimal DOM.
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'series-badge-'));
  const entry = join(dir, 'entry.jsx');
  await writeFile(entry, `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { MediaCard } from ${JSON.stringify(join(root, 'frontend/ui/MediaCard.web.jsx'))};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')],
    resolveExtensions: ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs'],
    alias: {
      'react-native': join(root, 'scripts/test-support/reactNativeStub.mjs'),
      'react-native-svg': join(root, 'scripts/test-support/reactNativeSvgStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"' },
    logLevel: 'error',
  });
  const mod = await import(pathToFileURL(outfile).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}

const doc = installFakeDom();
// The card's layout effects query and measure the DOM; this card has no such layout to check.
// Colour parsing draws on a 2D canvas, and the fallback colours are enough here.
const createElement = doc.createElement;
doc.createElement = name => Object.assign(createElement(name), {
  querySelector: () => null,
  querySelectorAll: () => [],
  closest: () => null,
  getBoundingClientRect: () => ({ x: 0, y: 0, top: 0, left: 0, width: 0, height: 0, right: 0, bottom: 0 }),
  ...(name === 'canvas' ? { getContext: () => null } : {}),
});
const { React, act, createRoot, MediaCard } = await load();
const tick = () => new Promise(done => setTimeout(done, 10));

function findAll(node, predicate, found = []) {
  if (node.nodeType === 1 && predicate(node)) found.push(node);
  for (const child of node.childNodes || []) findAll(child, predicate, found);
  return found;
}

async function renderCard(cornerChips) {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const view = createRoot(container);
  const model = {
    title: 'Series Book', href: '/x/series-book', image: { src: '' }, shape: 'poster',
    cornerChips, lines: [], actions: { items: [] },
  };
  await act(async () => { view.render(React.createElement(MediaCard, { model, onOpen: () => {} })); await tick(); });
  return { container, view };
}

test('a related series book labels its number in the top-right corner, above the title band', async () => {
  const { container, view } = await renderCard([
    { kind: 'series-position', text: '#2.5', title: 'Book 2.5 in series', position: 'top-right' },
  ]);
  const [badge] = findAll(container, node => node.attributes['aria-label'] === 'Book 2.5 in series');
  assert.ok(badge, 'the badge is announced with its series label');
  assert.equal(badge.textContent, '#2.5');
  assert.match(badge.attributes.class, /\babsolute\b/);
  assert.match(badge.attributes.class, /\btop-2\b/);
  assert.match(badge.attributes.class, /\bright-2\b/);
  // The related card's title band is an absolute z-10 layer over the poster bottom.
  assert.match(badge.attributes.class, /\bz-20\b/);
  await act(async () => view.unmount());
});

test('a card without a series position draws no series badge', async () => {
  const { container, view } = await renderCard([]);
  assert.equal(findAll(container, node => node.attributes['aria-label']?.startsWith('Book ')).length, 0);
  await act(async () => view.unmount());
});
