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
}

export function IconButton({ icon, label, onPress, disabled = false, color }: IconButtonProps) {
  const colors = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.button, (pressed || disabled) && styles.dimmed]}
    >
      <Ionicons name={icon} color={color ?? colors.primary} size={26} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: { minWidth: TOUCH, minHeight: TOUCH, alignItems: 'center', justifyContent: 'center', borderRadius: radius.pill },
  dimmed: { opacity: 0.6 },
});
