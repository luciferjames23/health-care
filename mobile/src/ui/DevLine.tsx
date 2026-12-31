import type { ReactNode } from 'react';
import { StyleSheet, Text } from 'react-native';

import { palette, space } from './theme';

/** Facts for developers and testers, such as the build. Never in a release build. */
export function DevLine({ children }: { children: ReactNode }) {
  if (!__DEV__) return null;
  return <Text style={styles.line}>{children}</Text>;
}

const styles = StyleSheet.create({
  line: { paddingVertical: space.xs, color: palette.muted, fontSize: 12, textAlign: 'center' },
});
