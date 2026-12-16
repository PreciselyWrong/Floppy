// The hours bar chart draws one gridline and one label per tick. The axis must
// stay at a handful of readable ticks whatever the maximum, and every label
// must stay short enough to fit beside the plot.
import assert from 'node:assert/strict';
import test from 'node:test';
import { axisTicks, formatAxisTick, niceStep } from '../frontend/ui/statisticsAxis.js';

const MAXIMA = [0.05, 0.4, 1, 3, 7, 12, 37, 94, 260, 940, 1234, 9999, 12345];

test('niceStep is 1, 2 or 5 times a power of ten', () => {
  assert.equal(niceStep(940), 200);
  assert.equal(niceStep(12), 5);
  assert.equal(niceStep(0.4), 0.1);
  for (const max of MAXIMA) {
    const step = niceStep(max);
    const mantissa = Number((step / 10 ** Math.floor(Math.log10(step))).toPrecision(9));
    assert.ok([1, 2, 5, 10].includes(mantissa), `${max} gave step ${step}`);
  }
});

test('axisTicks keeps four to seven ticks and covers the maximum', () => {
  for (const max of MAXIMA) {
    const { ticks, top } = axisTicks(max);
    assert.ok(ticks.length >= 4 && ticks.length <= 7, `${max} gave ${ticks.length} ticks`);
    assert.ok(top >= max, `${max} gave top ${top}`);
    assert.equal(ticks[0], 0);
    assert.equal(ticks.at(-1), top);
  }
  assert.deepEqual(axisTicks(940).ticks, [0, 200, 400, 600, 800, 1000]);
});

test('axisTicks does not add a tick for floating point noise', () => {
  const ticks = axisTicks(0.3).ticks.map(tick => Number(tick.toFixed(2)));
  assert.deepEqual(ticks, [0, 0.1, 0.2, 0.3]);
});

test('formatAxisTick shortens large values and keeps small ones readable', () => {
  assert.equal(formatAxisTick(1000), '1k');
  assert.equal(formatAxisTick(1200), '1.2k');
  assert.equal(formatAxisTick(200), '200');
  assert.equal(formatAxisTick(0.1 * 3), '0.3');
  for (const max of MAXIMA) {
    for (const tick of axisTicks(max).ticks) {
      assert.ok(formatAxisTick(tick).length <= 5, `${max} tick ${tick}`);
    }
  }
});
