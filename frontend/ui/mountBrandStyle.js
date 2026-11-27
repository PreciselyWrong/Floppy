// Browser paint for the shared Brand component: the wordmark font stacks and
// the gradient fills (clipped to the glyphs), which React Native cannot draw.
// Values mirror the .brand-wordmark rules the server fallback uses.

const FONTS = {
  display: '"Floppy Display", ui-sans-serif, system-ui, sans-serif',
  sans: 'ui-sans-serif, system-ui, sans-serif',
  serif: 'ui-serif, Georgia, Cambria, "Times New Roman", serif',
  mono: 'ui-monospace, "Cascadia Mono", "Segoe UI Mono", monospace',
};
const GLASS_GRADIENT = 'linear-gradient(110deg, #ffffff, #a5f3fc 52%, #c4b5fd)';

const clipped = backgroundImage => ({ backgroundImage, backgroundClip: 'text', color: 'transparent' });

export function brandPresentation(brand, palette) {
  if (!brand) return undefined;
  const glass = document.documentElement.classList.contains('glass');
  return {
    fonts: FONTS,
    paints: {
      theme_gradient: clipped(glass
        ? GLASS_GRADIENT
        : `linear-gradient(110deg, ${palette.text}, ${palette.accent})`),
      custom_gradient: clipped(`linear-gradient(110deg, ${brand.colorStart}, ${brand.colorEnd})`),
    },
  };
}
