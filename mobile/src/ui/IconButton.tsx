import Ionicons from '@expo/vector-icons/Ionicons';
import { Pressable, StyleSheet } from 'react-native';

import type { IconName } from './Icon';
import { radius, TOUCH } from './theme';
import { useTheme } from './ThemeContext';

interface IconButtonProps {
  icon: IconName;
  /** Read aloud: an icon says nothing by itself. */
  label: string;
  onPress: () => void;
  disabled?: boolean;
  color?: string;
  /** On a round field in the primary colour. */
  filled?: boolean;
  /** Mirrors an icon that points to a side, for right-to-left languages. */
  mirrored?: boolean;
}

export function IconButton({ icon, label, onPress, disabled = false, color, filled = false, mirrored = false }: IconButtonProps) {
  const colors = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.button, filled && { backgroundColor: colors.primary }, (pressed || disabled) && styles.dimmed]}
    >
      <Ionicons
        name={icon}
        color={color ?? (filled ? colors.onPrimary : colors.primary)}
        size={filled ? 22 : 26}
        style={mirrored && styles.mirrored}
      />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: { minWidth: TOUCH, minHeight: TOUCH, alignItems: 'center', justifyContent: 'center', borderRadius: radius.pill },
  mirrored: { transform: [{ scaleX: -1 }] },
  dimmed: { opacity: 0.6 },
});
