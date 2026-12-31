import { brandFrom, contrast, FALLBACK_PRIMARY, palette, tones, TOUCH } from '../theme';

jest.mock('expo-secure-store', () => ({}));

test('the contrast is that of WCAG', () => {
  expect(contrast('#000', '#FFFFFF')).toBeCloseTo(21);
  expect(contrast('#777777', '#FFFFFF')).toBeCloseTo(4.48, 2);
});

test('every text colour can be read on the background and on a card', () => {
  const { text, muted, placeholder, success, warning, danger, info } = palette;
  for (const color of [text, muted, placeholder, success, warning, danger, info]) {
    for (const below of [palette.card, palette.background]) expect(contrast(color, below)).toBeGreaterThanOrEqual(4.5);
  }
  for (const { color, background } of Object.values(tones)) expect(contrast(color, background)).toBeGreaterThanOrEqual(4.5);
});

test("the hospital's own colour is used as it is when it can be read", () => {
  expect(brandFrom('#1D4ED8').primary).toBe('#1D4ED8');
  expect(brandFrom(' #0f766e ').primary).toBe('#0F766E');
  expect(brandFrom('#00f').primary).toBe('#0000FF');
});

test.each(['#FFEB3B', '#FFFFFF', '#7DD3FC', '#F97316'])('%s is too light, so it is made darker', (color) => {
  const { primary, primarySoft } = brandFrom(color);
  for (const other of [palette.onPrimary, palette.background, primarySoft]) {
    expect(contrast(primary, other)).toBeGreaterThanOrEqual(4.5);
  }
});

test.each([undefined, null, '', 'teal', '#12', 'rgb(1,2,3)'])('%p gives the calm teal', (color) => {
  expect(brandFrom(color)).toEqual(brandFrom(FALLBACK_PRIMARY));
  expect(brandFrom(color).primary).toBe(FALLBACK_PRIMARY);
});

test('touch targets are at least 48 dp', () => {
  expect(TOUCH).toBeGreaterThanOrEqual(48);
});
