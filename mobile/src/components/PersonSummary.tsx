import { StyleSheet, Text, View } from 'react-native';

import { Avatar, palette, space, type } from '../ui';

/** A doctor or patient: initials, the name and what is known. Empty lines are left out. */
export function PersonSummary({ name, lines }: { name: string; lines: (string | false | null | undefined)[] }) {
  return (
    <View style={styles.person}>
      <Avatar name={name} />
      <View style={styles.about}>
        <Text style={styles.name}>{name}</Text>
        {lines.map(
          (line, index) =>
            !!line && (
              <Text key={index} style={styles.line}>
                {line}
              </Text>
            ),
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  person: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  about: { flex: 1 },
  name: { ...type.strong, color: palette.text, fontWeight: '700' },
  line: { ...type.small, color: palette.muted },
});
