import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(
  new URL('../src/static/js/nav-prefetch.js', import.meta.url),
  'utf8',
);

function loadHelper(overrides = {}) {
  const listeners = new Map();
  const sandbox = {
    window: {
      location: {
        origin: 'https://floppy.local',
        href: 'https://floppy.local/',
        pathname: '/',
        search: '',
      },
      matchMedia: () => ({ matches: false }),
      ...overrides.window,
    },
    document: {
      addEventListener(type, fn) {
        listeners.set(type, fn);
      },
      body: {
        addEventListener(type, fn) {
          listeners.set(`body:${type}`, fn);
        },
      },
      getElementById: () => null,
      ...overrides.document,
    },
    navigator: {
      connection: { saveData: false, effectiveType: '4g' },
      ...overrides.navigator,
    },
    URL,
    Map,
    Set,
    Date,
    setTimeout,
    clearTimeout,
    fetch: overrides.fetch || (async () => ({ ok: true })),
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(source, sandbox);
  return { api: sandbox.window.__floppyNavPrefetch, listeners };
}

test('skeletonVariantForPath distinguishes detail pages from grids', () => {
  const { api } = loadHelper();
  assert.equal(api.skeletonVariantForPath('/media/movie/123'), 'detail');
  assert.equal(api.skeletonVariantForPath('/tv/42/season/1'), 'detail');
  assert.equal(api.skeletonVariantForPath('/person/99'), 'detail');
  assert.equal(api.skeletonVariantForPath('/music/album/10'), 'detail');
  assert.equal(api.skeletonVariantForPath('/'), 'grid');
  assert.equal(api.skeletonVariantForPath('/movies/'), 'grid');
  assert.equal(api.skeletonVariantForPath('/lists/'), 'grid');
  assert.equal(api.skeletonVariantForPath('/history/'), 'grid');
});

test('shouldPrefetchUrl allows same-origin read pages and skips unsafe links', () => {
  const { api } = loadHelper();
  assert.equal(api.shouldPrefetchUrl('https://floppy.local/movies/'), true);
  assert.equal(api.shouldPrefetchUrl('https://floppy.local/media/movie/123'), true);
  assert.equal(api.shouldPrefetchUrl('https://floppy.local/'), false); // current page
  assert.equal(api.shouldPrefetchUrl('https://example.com/movies/'), false);
  assert.equal(api.shouldPrefetchUrl('https://floppy.local/accounts/logout/'), false);
  assert.equal(api.shouldPrefetchUrl('https://floppy.local/admin/'), false);
  assert.equal(api.shouldPrefetchUrl('https://floppy.local/export/download'), false);
});

test('shouldPrefetchUrl respects Save-Data and slow 2G connections', () => {
  const { api: saveDataApi } = loadHelper({
    navigator: { connection: { saveData: true, effectiveType: '4g' } },
  });
  assert.equal(saveDataApi.shouldPrefetchUrl('https://floppy.local/movies/'), false);

  const { api: slowApi } = loadHelper({
    navigator: { connection: { saveData: false, effectiveType: '2g' } },
  });
  assert.equal(slowApi.shouldPrefetchUrl('https://floppy.local/movies/'), false);
});
