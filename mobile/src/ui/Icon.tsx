import Ionicons from '@expo/vector-icons/Ionicons';
import type { ComponentProps } from 'react';
import { StyleSheet, View } from 'react-native';

import { radius, tones, type Tone } from './theme';
import { useTheme } from './ThemeContext';

export type IconName = ComponentProps<typeof Ionicons>['name'];

/** An icon in a round, softly coloured field: in the primary colour, or in that of a status. */
export function IconBubble({ name, size = 24, tone }: { name: IconName; size?: number; tone?: Tone }) {
  const colors = useTheme();
  const side = size * 2;
  const { color, background } = tone ? tones[tone] : { color: colors.primary, background: colors.primarySoft };
  return (
    <View style={[styles.bubble, { width: side, height: side, backgroundColor: background }]}>
      <Ionicons name={name} color={color} size={size} />
    </View>
  );
}

const styles = StyleSheet.create({
  bubble: { alignItems: 'center', justifyContent: 'center', borderRadius: radius.pill },
});
