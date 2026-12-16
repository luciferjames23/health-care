import { StyleSheet, Text, View } from 'react-native';

import { colors } from '../../components/ui';

// Placeholder until the list is built.
export default function AppointmentsScreen() {
  return (
    <View style={styles.container}>
      <Text style={styles.text}>Your appointments will be listed here soon.</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: colors.background },
  text: { color: colors.muted, fontSize: 16, textAlign: 'center' },
});
