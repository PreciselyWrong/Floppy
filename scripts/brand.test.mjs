// The shared Brand component renders the server-resolved branding: a text
// wordmark with its typography and paint, an uploaded image, or a hidden mark
// whose label shows only while the link has keyboard focus.
import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const root = resolve(import.meta.dirname, '..');

// Keeps what the assertions need: style as JSON, the link target and the
// label, and drives Pressable render props with a forced focus state.
const stub = `
import React from 'react';
export const StyleSheet = { create: styles => styles };
const flat = style => Array.isArray(style) ? Object.assign({}, ...style.flat(Infinity).filter(Boolean)) : style || {};
const host = tag => function Host({ children, style, href, accessibilityLabel, source }) {
  const state = { focused: globalThis.__focused === true };
  const resolved = typeof style === 'function' ? style(state) : style;
  return React.createElement(tag, {
    'data-style': JSON.stringify(flat(resolved)), href, 'aria-label': accessibilityLabel, src: source?.uri,
  }, typeof children === 'function' ? children(state) : children);
};
export const Image = host('img');
export const Pressable = host('a');
export const Text = host('span');
`;

async function load() {
  const dir = await mkdtemp(join(tmpdir(), 'brand-'));
  const stubFile = join(dir, 'stub.jsx');
  const outfile = join(dir, 'out.mjs');
  const entry = join(dir, 'entry.jsx');
  await writeFile(stubFile, stub);
  await writeFile(entry, `
    export { default as React } from 'react';
    export { renderToStaticMarkup } from 'react-dom/server';
    export { Brand } from ${JSON.stringify(join(root, 'frontend/ui/Brand.jsx'))};
  `);
  await build({
    entryPoints: [entry], bundle: true, format: 'esm', platform: 'node', outfile,
    jsx: 'automatic', nodePaths: [join(root, 'node_modules')],
    define: { 'process.env.NODE_ENV': '"development"' },
    banner: { js: "import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);" },
    alias: { 'react-native': stubFile }, logLevel: 'error',
  });
  const mod = await import(pathToFileURL(outfile).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}

const { Brand, React, renderToStaticMarkup } = await load();

const palette = { text: '#eeeeee', radius: 6, focusStyle: { outlineWidth: 2 } };
const base = { href: '/', label: 'Floppy home', alt: 'Floppy', text: 'My Wordmark', font: 'serif', fill: 'custom_solid',
  size: 32, weight: 600, spacing: 3, colorStart: '#e8f8ff', colorEnd: '#638bff', image: '' };
const render = (brand, extra = {}) => renderToStaticMarkup(
  React.createElement(Brand, { brand, palette, platformProps: { href: '/' }, ...extra })).replaceAll('&quot;', '"');

test('text wordmark carries its typography, colour and home link', () => {
  const html = render({ ...base, mode: 'text' });
  assert.match(html, /aria-label="Floppy home"/);
  assert.match(html, /href="\/"/);
  assert.match(html, /My Wordmark/);
  for (const part of ['"fontSize":32', '"fontWeight":"600"', '"letterSpacing":3', '"color":"#e8f8ff"', '"fontFamily":"serif"']) {
    assert.ok(html.includes(part), part);
  }
});

test('gradient fills use the adapter paint and fall back to a solid colour', () => {
  const paint = { backgroundClip: 'text', color: 'transparent' };
  const presentation = { fonts: { display: 'Floppy Display' }, paints: { custom_gradient: paint } };
  const painted = render({ ...base, mode: 'text', font: 'display', fill: 'custom_gradient' }, { presentation });
  assert.ok(painted.includes('"backgroundClip":"text"'));
  assert.ok(painted.includes('"fontFamily":"Floppy Display"'));
  assert.ok(render({ ...base, mode: 'text', fill: 'theme_gradient' }).includes('"color":"#eeeeee"'));
});

test('custom image renders as a labelled image inside the home link', () => {
  const html = render({ ...base, mode: 'custom', alt: 'Acme', image: 'data:image/webp;base64,AAAA' });
  assert.match(html, /<img[^>]*src="data:image\/webp;base64,AAAA"/);
  assert.match(html, /aria-label="Acme"/);
});

test('hidden mark shows its label only while focused', () => {
  const hidden = { ...base, mode: 'hidden' };
  globalThis.__focused = false;
  assert.doesNotMatch(render(hidden), /Floppy<\/span>/);
  assert.match(render(hidden), /aria-label="Floppy home"/);
  globalThis.__focused = true;
  const focused = render(hidden);
  globalThis.__focused = false;
  assert.match(focused, /Floppy<\/span>/);
  assert.ok(focused.includes('"outlineWidth":2'));
});
