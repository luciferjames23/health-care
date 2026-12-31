import { StyleSheet, Text, View } from 'react-native';

import { radius } from './theme';
import { useTheme } from './ThemeContext';

const TITLES = /^(dr|mr|mrs|ms|miss|prof)\.?$/i;

/** "Dr. Asha Rao" -> "AR". Of the first and the last name, in any script. */
export function initials(name: string): string {
  const words = name.split(/[\s.]+/).filter((word) => word && !TITLES.test(word));
  const used = words.length > 1 ? [words[0], words[words.length - 1]] : words;
  // Array.from keeps a character together that takes two places in a string.
  return used.map((word) => Array.from(word)[0].toUpperCase()).join('');
}

/** Decoration next to a name that is also there as a text, so it is not read aloud. */
export function Avatar({ name, size = 48 }: { name: string; size?: number }) {
  const colors = useTheme();
  return (
    <View
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      style={[styles.circle, { width: size, height: size, backgroundColor: colors.primarySoft }]}
    >
      {/* The circle has a fixed size, so its letters do not grow with the font size of the phone. */}
      <Text allowFontScaling={false} style={[styles.text, { color: colors.primary, fontSize: size * 0.38 }]}>
        {initials(name)}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  circle: { alignItems: 'center', justifyContent: 'center', borderRadius: radius.pill },
  text: { fontWeight: '700' },
});
