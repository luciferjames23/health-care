import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { palette, radius, space, TOUCH, type, useTheme } from '../ui';

interface ChoiceProps<T> {
  label: string;
  options: { value: T; label: TextKey }[];
  value: T | null;
  onChange: (value: T) => void;
  disabled: boolean;
}

/** One of a few options, as chips. */
export function Choice<T extends string>({ label, options, value, onChange, disabled }: ChoiceProps<T>) {
  const t = useTranslate();
  const colors = useTheme();
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <View style={styles.options}>
        {options.map((option) => {
          const chosen = option.value === value;
          return (
            <Pressable
              key={option.value}
              accessibilityRole="radio"
              accessibilityLabel={`${label}: ${t(option.label)}`}
              accessibilityState={{ checked: chosen, disabled }}
              disabled={disabled}
              onPress={() => onChange(option.value)}
              style={[styles.option, chosen && { borderColor: colors.primary, backgroundColor: colors.primary }]}
            >
              <Text style={[styles.optionText, chosen && styles.chosenText]}>{t(option.label)}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  field: { gap: space.xs },
  label: { ...type.small, color: palette.muted, fontWeight: '600' },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s },
  option: {
    maxWidth: '100%',
    minHeight: TOUCH,
    justifyContent: 'center',
    paddingHorizontal: space.l,
    paddingVertical: space.s,
    borderWidth: 1,
    borderColor: palette.border,
    borderRadius: radius.pill,
    backgroundColor: palette.card,
  },
  optionText: { ...type.body, color: palette.text },
  chosenText: { color: palette.onPrimary, fontWeight: '600' },
});
