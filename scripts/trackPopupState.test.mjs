import test from 'node:test';
import assert from 'node:assert/strict';
import { trackPopupIsOpen } from '../frontend/ui/trackPopupState.web.js';

// A node removed from the document reports no computed display, so an
// "is not none" check reads it as open. An OOB swap detaches the popup while
// the track dialog is open; the dialog must then close instead of staying up.
test('a popup detached from the document is closed', () => {
  globalThis.getComputedStyle = () => ({ display: '' });
  assert.equal(trackPopupIsOpen({ isConnected: false }), false);
});

test('an attached popup is open unless its display is none', () => {
  globalThis.getComputedStyle = node => ({ display: node.hidden ? 'none' : 'flex' });
  assert.equal(trackPopupIsOpen({ isConnected: true, hidden: true }), false);
  assert.equal(trackPopupIsOpen({ isConnected: true, hidden: false }), true);
});

test('a missing popup is closed', () => {
  assert.equal(trackPopupIsOpen(null), false);
});
