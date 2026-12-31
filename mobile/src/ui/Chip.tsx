import Ionicons from '@expo/vector-icons/Ionicons';
import { Pressable, StyleSheet, Text } from 'react-native';

import type { IconName } from './Icon';
import { radius, space, TOUCH, type } from './theme';
import { useTheme } from './ThemeContext';

const COMPACT = 40;

interface ChipProps {
  label: string;
  onPress: () => void;
  chosen?: boolean;
  disabled?: boolean;
  icon?: IconName;
  /** An arrow at the end: the chip opens a list. */
  opensList?: boolean;
  /** Lower, for a header. The area that can be tapped stays 48 dp. */
  compact?: boolean;
  /** A long label goes on below, where there is room for it, and is not cut off. */
  wrap?: boolean;
  /** As wide as its place in a grid, with the text in the middle. */
  fill?: boolean;
  /** When the text alone does not say what the chip does. */
  accessibilityLabel?: string;
}

export function Chip({
  label,
  onPress,
  chosen = false,
  disabled = false,
  icon,
  opensList = false,
  compact = false,
  wrap = !opensList,
  fill = false,
  accessibilityLabel,
}: ChipProps) {
  const colors = useTheme();
  const color = chosen ? colors.onPrimary : colors.primary;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? label}
      accessibilityValue={accessibilityLabel ? { text: label } : undefined}
      accessibilityState={{ selected: chosen, disabled }}
      disabled={disabled}
      hitSlop={compact ? (TOUCH - COMPACT) / 2 : undefined}
      onPress={onPress}
      style={({ pressed }) => [
        styles.chip,
        compact && styles.compact,
        fill && styles.fill,
        { borderColor: colors.primary, backgroundColor: chosen ? colors.primary : colors.card },
        (pressed || disabled) && styles.dimmed,
      ]}
    >
      {icon && <Ionicons name={icon} color={color} size={18} />}
      <Text
        numberOfLines={wrap ? undefined : 1}
        maxFontSizeMultiplier={compact ? 1.4 : undefined} // a header must leave room for the screen
        style={[styles.text, fill && styles.centered, { color }]}
      >
        {label}
      </Text>
      {opensList && <Ionicons name="chevron-down" color={color} size={16} />}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  chip: {
    maxWidth: '100%',
    minHeight: TOUCH,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.xs,
    paddingVertical: space.s,
    paddingHorizontal: space.l,
    borderRadius: radius.pill,
    borderWidth: 1,
  },
  compact: { minHeight: COMPACT, paddingVertical: space.xs, paddingHorizontal: space.m },
  fill: { width: '100%', justifyContent: 'center', paddingHorizontal: space.s, borderRadius: radius.m },
  centered: { textAlign: 'center' },
  dimmed: { opacity: 0.6 },
  text: { ...type.strong, flexShrink: 1 },
});
