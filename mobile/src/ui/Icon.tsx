import Ionicons from '@expo/vector-icons/Ionicons';
import type { ComponentProps } from 'react';
import { StyleSheet, View } from 'react-native';

import { radius } from './theme';
import { useTheme } from './ThemeContext';

export type IconName = ComponentProps<typeof Ionicons>['name'];

/** An icon in a round, softly coloured field. */
export function IconBubble({ name, size = 24 }: { name: IconName; size?: number }) {
  const colors = useTheme();
  const side = size * 2;
  return (
    <View style={[styles.bubble, { width: side, height: side, backgroundColor: colors.primarySoft }]}>
      <Ionicons name={name} color={colors.primary} size={size} />
    </View>
  );
}

const styles = StyleSheet.create({
  bubble: { alignItems: 'center', justifyContent: 'center', borderRadius: radius.pill },
});
