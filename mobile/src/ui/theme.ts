/** The design tokens of the app. Colours of the hospital's brand come from useTheme (ThemeContext.tsx). */

/** A calm teal, for when the hospital has not set a colour. */
export const FALLBACK_PRIMARY = '#0F766E';

/** The same for every hospital. Every text colour has a contrast of at least 4.5:1 on background and card. */
export const palette = {
  background: '#F4F7F8',
  card: '#FFFFFF',
  text: '#111827',
  muted: '#4B5563',
  placeholder: '#636B78',
  border: '#D1D5DB',
  divider: '#E5E7EB',
  skeleton: '#E2E8EC',
  onPrimary: '#FFFFFF',
  success: '#166534',
  warning: '#92400E',
  danger: '#B91C1C',
  info: '#1E40AF',
};

/** Text and background of badges and notices. */
export const tones = {
  success: { color: '#166534', background: '#DCFCE7' },
  warning: { color: '#92400E', background: '#FEF3C7' },
  danger: { color: '#991B1B', background: '#FEE2E2' },
  info: { color: '#1E40AF', background: '#DBEAFE' },
  accent: { color: '#6B21A8', background: '#F3E8FF' },
  neutral: { color: '#374151', background: '#E5E7EB' },
} as const;
export type Tone = keyof typeof tones;

export const space = { xs: 4, s: 8, m: 12, l: 16, xl: 24, xxl: 32 } as const;
export const radius = { m: 12, l: 16, pill: 999 } as const;

/** The smallest side of anything that can be tapped, in dp. */
export const TOUCH = 48;

/** Sizes grow with the font size of the phone, so nothing with a text may have a fixed height. */
export const type = {
  display: { fontSize: 28, lineHeight: 36, fontWeight: '700' },
  title: { fontSize: 24, lineHeight: 32, fontWeight: '700' },
  heading: { fontSize: 20, lineHeight: 28, fontWeight: '700' },
  strong: { fontSize: 16, lineHeight: 24, fontWeight: '600' },
  body: { fontSize: 16, lineHeight: 24, fontWeight: '400' },
  /** Only for what goes with a body text: a label, a time, a badge. */
  small: { fontSize: 14, lineHeight: 20, fontWeight: '400' },
} as const;

export const shadow = {
  shadowColor: '#0F172A',
  shadowOffset: { width: 0, height: 2 },
  shadowOpacity: 0.06,
  shadowRadius: 8,
  elevation: 2,
} as const;

type Rgb = [number, number, number];

function toRgb(hex: string): Rgb | null {
  const short = /^#([\da-f])([\da-f])([\da-f])$/i.exec(hex);
  const long = /^#([\da-f]{2})([\da-f]{2})([\da-f]{2})$/i.exec(hex);
  const found = short ? short.slice(1).map((digit) => digit + digit) : long?.slice(1);
  return found ? (found.map((part) => parseInt(part, 16)) as Rgb) : null;
}

const toHex = (rgb: Rgb) =>
  `#${rgb.map((part) => Math.round(part).toString(16).padStart(2, '0')).join('')}`.toUpperCase();

/** `amount` 0 is `from`, 1 is `to`. */
const mix = (from: Rgb, to: Rgb, amount: number) =>
  from.map((part, index) => part + (to[index] - part) * amount) as Rgb;

function luminance(rgb: Rgb): number {
  const [r, g, b] = rgb.map((part) => {
    const value = part / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** The contrast of WCAG, from 1 to 21. Both colours are #RGB or #RRGGBB. */
export function contrast(first: string, second: string): number {
  const [a, b] = [first, second].map((hex) => luminance(toRgb(hex) ?? [0, 0, 0]));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

export interface Brand {
  primary: string;
  /** A light tint, for the background of something chosen and of icons. */
  primarySoft: string;
}

/**
 * The colours made from the hospital's own. A colour that is too light to read, as a text or below a white
 * one, is made darker. Anything that is not a colour gives the fallback.
 */
export function brandFrom(color?: string | null): Brand {
  let rgb = toRgb((color ?? '').trim()) ?? toRgb(FALLBACK_PRIMARY)!;
  for (;;) {
    const primary = toHex(rgb);
    const primarySoft = toHex(mix(rgb, [255, 255, 255], 0.9));
    if ([palette.card, palette.background, primarySoft].every((other) => contrast(primary, other) >= 4.5)) {
      return { primary, primarySoft };
    }
    rgb = mix(rgb, [0, 0, 0], 0.08);
  }
}
