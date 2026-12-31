import { StyleSheet, Text, View } from 'react-native';

import { Button } from './Button';
import { IconBubble, type IconName } from './Icon';
import { palette, space, type } from './theme';

interface EmptyStateProps {
  icon?: IconName;
  text: string;
  action?: { title: string; onPress: () => void };
}

export function EmptyState({ icon = 'file-tray-outline', text, action }: EmptyStateProps) {
  return (
    <View style={styles.box}>
      <IconBubble name={icon} size={28} />
      <Text style={styles.text}>{text}</Text>
      {action && <Button title={action.title} onPress={action.onPress} />}
    </View>
  );
}

const styles = StyleSheet.create({
  box: { alignItems: 'center', gap: space.m, paddingVertical: space.l, paddingHorizontal: space.s },
  text: { ...type.body, color: palette.muted, textAlign: 'center' },
});
