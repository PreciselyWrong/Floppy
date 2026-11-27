import React from 'react';
import { Image, Pressable, StyleSheet, Text } from 'react-native';

// The user's branding (a text wordmark, an uploaded image or a hidden mark)
// shared by the sidebar and the public top bar. The server resolves and
// validates the values; `presentation` lets a browser adapter supply the
// display font stack and gradient paints that React Native cannot express.

const GENERIC_FONTS = { serif: 'serif', mono: 'monospace' };

function wordmarkColor(brand, palette, presentation) {
  if (brand.fill === 'custom_solid') return { color: brand.colorStart };
  const paint = presentation?.paints?.[brand.fill];
  if (paint) return paint;
  return { color: brand.fill === 'custom_gradient' ? brand.colorStart : palette.text };
}

function Mark({ brand, palette, presentation }) {
  if (brand.mode === 'custom') {
    return <Image accessible accessibilityLabel={brand.alt} resizeMode="contain"
      source={{ uri: brand.image }} style={styles.image} />;
  }
  const fontFamily = presentation?.fonts?.[brand.font] ?? GENERIC_FONTS[brand.font];
  return <Text style={[styles.wordmark, {
    fontFamily,
    fontSize: brand.size,
    fontWeight: String(brand.weight),
    letterSpacing: brand.spacing,
    lineHeight: Math.round(brand.size * 1.05),
  }, wordmarkColor(brand, palette, presentation)]}>{brand.text}</Text>;
}

export function Brand({ brand, palette, platformProps, onPress, presentation, align = 'center' }) {
  const webLink = Boolean(platformProps?.href);
  const hidden = brand.mode === 'hidden';
  return <Pressable {...platformProps} accessibilityRole="link"
    accessibilityLabel={brand.label} onPress={webLink ? undefined : onPress}
    style={({ focused }) => [styles.link, align === 'start' && styles.start,
      hidden && styles.hidden, { borderRadius: palette.radius }, focused && palette.focusStyle]}>
    {({ focused }) => hidden
      ? (focused ? <Text style={[styles.reveal, { color: palette.text }]}>{brand.alt}</Text> : null)
      : <Mark brand={brand} palette={palette} presentation={presentation} />}
  </Pressable>;
}

const styles = StyleSheet.create({
  link: { maxWidth: '100%', alignItems: 'center', justifyContent: 'center', alignSelf: 'center' },
  start: { alignSelf: 'flex-start' },
  hidden: { minHeight: 44, minWidth: 44 },
  image: { width: 176, height: 48 },
  wordmark: { maxWidth: 224, textAlign: 'center' },
  reveal: { paddingHorizontal: 12, paddingVertical: 8, fontSize: 14, fontWeight: '600' },
});
