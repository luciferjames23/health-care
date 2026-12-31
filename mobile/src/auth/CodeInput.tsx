import { useState } from 'react';
import { Platform, StyleSheet, Text, TextInput, View } from 'react-native';

import { palette, radius, space, useTheme } from '../ui';
import { onlyDigits } from './phone';

const LENGTH = 6;

interface CodeInputProps {
  label: string;
  value: string;
  onChange: (code: string) => void;
  disabled: boolean;
  invalid: boolean;
}

/**
 * Six boxes with one text box over them: so the next box follows by itself, and pasting, deleting, the code
 * from a message and a screen reader work as in any other field.
 */
export function CodeInput({ label, value, onChange, disabled, invalid }: CodeInputProps) {
  const colors = useTheme();
  const [focused, setFocused] = useState(false);
  const next = Math.min(value.length, LENGTH - 1);
  return (
    <View style={styles.code}>
      <View style={styles.boxes} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
        {Array.from({ length: LENGTH }, (_, index) => {
          const active = focused && index === next;
          const borderColor = invalid ? colors.danger : active || value[index] ? colors.primary : colors.border;
          return (
            <View key={index} testID="code-box" style={[styles.box, active && styles.active, { borderColor }]}>
              <Text maxFontSizeMultiplier={1.3} style={styles.digit}>
                {value[index] ?? ''}
              </Text>
            </View>
          );
        })}
      </View>
      <TextInput
        style={styles.input}
        accessibilityLabel={label}
        keyboardType="number-pad"
        textContentType="oneTimeCode"
        autoComplete={Platform.OS === 'android' ? 'sms-otp' : 'one-time-code'}
        autoFocus
        caretHidden
        value={value}
        onChangeText={(text) => onChange(onlyDigits(text).slice(0, LENGTH))}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        editable={!disabled}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  code: { direction: 'ltr', width: '100%', maxWidth: 360, alignSelf: 'center' }, // a number is never turned around
  boxes: { flexDirection: 'row', gap: space.s },
  box: {
    flex: 1,
    height: 60,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1.5,
    borderRadius: radius.m,
    backgroundColor: palette.card,
  },
  active: { borderWidth: 2.5 },
  digit: { color: palette.text, fontSize: 26, fontWeight: '700' },
  // Its own text is invisible: the boxes show the digits.
  input: { position: 'absolute', top: 0, bottom: 0, start: 0, end: 0, padding: 0, color: 'transparent', fontSize: 16 },
});
