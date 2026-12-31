import { StyleSheet, Text } from 'react-native';

import { radius, space, tones, type, type Tone } from './theme';

/** `small` is for a column of a table. */
export function Badge({ label, tone = 'neutral', small = false }: { label: string; tone?: Tone; small?: boolean }) {
  const { color, background } = tones[tone];
  return <Text style={[styles.badge, small && styles.small, { color, backgroundColor: background }]}>{label}</Text>;
}

const styles = StyleSheet.create({
  badge: {
    ...type.small,
    alignSelf: 'flex-start',
    overflow: 'hidden', // rounds the background on iOS
    paddingVertical: 2,
    paddingHorizontal: 10,
    borderRadius: radius.m,
    fontWeight: '600',
  },
  small: { paddingHorizontal: space.s - 2, borderRadius: space.s, fontSize: 12, lineHeight: 16 },
});
