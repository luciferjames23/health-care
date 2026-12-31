import { StyleSheet, View } from 'react-native';

import { palette } from './theme';

export function Divider() {
  return <View style={styles.line} />;
}

const styles = StyleSheet.create({ line: { height: StyleSheet.hairlineWidth, backgroundColor: palette.border } });
