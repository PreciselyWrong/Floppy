// The Home Activity Journal row: HomeShelves draws a `kind: 'journal'` row as
// day headers and a vertical list instead of an empty rail. Renders the real
// shared HomeShelves with react-dom over a minimal DOM.
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');
const support = join(root, 'scripts', 'test-support');

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'home-journal-'));
  const entry = join(dir, 'entry.jsx');
  await writeFile(entry, `
    export { default as React, act } from 'react';
    export { createRoot } from 'react-dom/client';
    export { HomeShelves } from ${JSON.stringify(join(root, 'frontend/ui/HomeShelves.jsx'))};
  `);
  const outfile = join(dir, 'out.mjs');
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile, jsx: 'automatic',
    nodePaths: [join(root, 'node_modules')],
    resolveExtensions: ['.native.jsx', '.native.js', '.jsx', '.js', '.mjs'],
    alias: {
      'react-native': join(support, 'reactNativeStub.mjs'),
      'react-native-svg': join(support, 'reactNativeSvgStub.mjs'),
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
const { React, act, createRoot, HomeShelves } = await load();
const tick = () => new Promise(done => setTimeout(done, 10));

function labelsIn(node, found = []) {
  const label = node.getAttribute?.('aria-label');
  if (label) found.push(label);
  (node.childNodes || []).forEach(child => labelsIn(child, found));
  return found;
}

const journalRow = {
  rowId: 7,
  rowType: 'watch_history',
  kind: 'journal',
  title: 'Activity Journal',
  url: '/history/',
  items: [],
  total: 2,
  loadedCount: 2,
  journal: {
    historyUrl: '/history/',
    labels: { viewHistory: 'View Full History', episodes: 'episodes', minutes: 'min', rewatch: 'rewatch', toggleEpisodes: 'Toggle episodes for' },
    days: [{
      key: '2026-08-25', weekday: 'Tuesday', dateLabel: '25 August 2026', runtimeLabel: '3h 10min',
      items: [
        {
          key: 'binge-1', isGroup: true, mediaType: 'episode', href: '/details/tmdb/tv/1399/thrones',
          image: '/img/thrones.jpg', title: 'Thrones', episodeRange: 'S01E01-E02', time: '21:00',
          runtimeMinutes: 100, count: 2,
          episodes: [{ key: 'e2', href: '/details/e2', episodeCode: 'S01E02', title: 'Chapter 2', time: '21:50', runtimeMinutes: 50 }],
        },
        {
          key: 'm-1', isGroup: false, mediaType: 'movie', href: '/details/tmdb/movie/603/journal-movie',
          image: '/img/movie.jpg', title: 'Journal Movie', episodeCode: null, time: '18:00',
          runtimeMinutes: 90, rewatchCount: 0, score: '8', publicScore: null,
        },
      ],
    }],
  },
};

test('a journal row renders its days and entries instead of an empty rail', async () => {
  const container = doc.createElement('div');
  doc.body.appendChild(container);
  const view = createRoot(container);
  const loadMore = [];
  await act(async () => {
    view.render(React.createElement(HomeShelves, {
      groups: [{ mediaType: 'all', label: 'All', rows: [journalRow] }],
      onLoadMore: row => { loadMore.push(row.rowId); return null; },
    }));
    await tick();
  });
  const text = container.textContent;
  for (const expected of ['Activity Journal', 'View Full History', 'Tuesday', '25 August 2026', '3h 10min',
    'Thrones', 'S01E01-E02', '100 min • 2 episodes', 'Journal Movie', '18:00 • 90 min', '★ 8']) {
    assert.ok(text.includes(expected), `shows ${expected}`);
  }
  assert.ok(!text.includes('Nothing here yet'), 'no empty rail');
  assert.ok(!text.includes('Chapter 2'), 'binge episodes start collapsed');
  assert.ok(labelsIn(container).includes('Toggle episodes for Thrones'), 'binge toggle is labelled');
  assert.deepEqual(loadMore, [], 'a journal never asks for more');
  await act(async () => view.unmount());
});
