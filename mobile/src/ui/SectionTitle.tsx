import { StyleSheet, Text } from 'react-native';

import { palette, space, type } from './theme';

export function SectionTitle({ children }: { children: string }) {
  return (
    <Text accessibilityRole="header" style={styles.title}>
      {children}
    </Text>
  );
}

const styles = StyleSheet.create({ title: { ...type.heading, marginTop: space.s, color: palette.text } });
