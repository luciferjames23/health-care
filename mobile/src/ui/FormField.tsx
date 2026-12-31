import { useState, type ReactNode } from 'react';
import { StyleSheet, Text, TextInput, View, type TextInputProps } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { palette, radius, space, TOUCH, type } from './theme';
import { useTheme } from './ThemeContext';

interface FieldProps {
  label: string;
  error?: string | null;
  optional?: boolean;
  children: ReactNode;
}

/** The label above and the error below something that is not a text box, such as a date. */
export function Field({ label, error, optional = false, children }: FieldProps) {
  const t = useTranslate();
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{optional ? `${label} ${t('optional')}` : label}</Text>
      {children}
      {!!error && (
        <Text accessibilityLiveRegion="polite" style={styles.error}>
          {error}
        </Text>
      )}
    </View>
  );
}

type FormFieldProps = Omit<FieldProps, 'children'> & TextInputProps;

export function FormField({ label, error, optional, style, onFocus, onBlur, ...input }: FormFieldProps) {
  const colors = useTheme();
  const [focused, setFocused] = useState(false);
  return (
    <Field label={label} error={error} optional={optional}>
      <TextInput
        accessibilityLabel={label}
        placeholderTextColor={colors.placeholder}
        {...input}
        onFocus={(event) => {
          setFocused(true);
          onFocus?.(event);
        }}
        onBlur={(event) => {
          setFocused(false);
          onBlur?.(event);
        }}
        style={[
          styles.input,
          input.multiline && styles.multiline,
          { borderColor: error ? colors.danger : focused ? colors.primary : colors.border },
          style,
        ]}
      />
    </Field>
  );
}

const styles = StyleSheet.create({
  field: { gap: space.xs },
  label: { ...type.small, color: palette.muted, fontWeight: '600' },
  input: {
    minHeight: TOUCH,
    paddingVertical: space.m,
    paddingHorizontal: space.l,
    borderWidth: 1.5,
    borderRadius: radius.m,
    backgroundColor: palette.card,
    color: palette.text,
    fontSize: type.body.fontSize,
  },
  multiline: { minHeight: 96, textAlignVertical: 'top' },
  error: { ...type.small, color: palette.danger },
});
