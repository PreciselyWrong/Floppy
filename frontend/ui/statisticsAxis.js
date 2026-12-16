// Gridline spacing for the Statistics bar charts. A step of 1, 2 or 5 times a
// power of ten keeps the axis at about five intervals for any maximum, whether
// the values are whole counts or fractional hours.
const NICE_MANTISSAS = [1, 2, 5, 10];
const TARGET_INTERVALS = 5;
const FLOAT_TOLERANCE = 1e-9;

export function niceStep(max) {
  const raw = max / TARGET_INTERVALS;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const mantissa = raw / magnitude;
  const nice = NICE_MANTISSAS.find(candidate => candidate >= mantissa - FLOAT_TOLERANCE);
  return nice * magnitude;
}

export function axisTicks(max) {
  const step = niceStep(max);
  const intervals = Math.max(1, Math.ceil(max / step - FLOAT_TOLERANCE));
  const ticks = Array.from({ length: intervals + 1 }, (_, index) => index * step);
  return { step, top: intervals * step, ticks };
}

// Large counts are shortened so a label never outgrows the axis column.
export function formatAxisTick(tick) {
  if (tick >= 1000) return `${Number((tick / 1000).toFixed(1))}k`;
  return String(Number(tick.toPrecision(6)));
}
