import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { colors } from './ui';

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
              style={[styles.option, chosen && styles.chosen]}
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
  field: { gap: 6 },
  label: { color: colors.muted },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  option: {
    maxWidth: '100%',
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 20,
    backgroundColor: colors.card,
  },
  chosen: { borderColor: colors.primary, backgroundColor: colors.primary },
  optionText: { color: colors.text, fontSize: 15 },
  chosenText: { color: '#FFFFFF', fontWeight: '600' },
});
