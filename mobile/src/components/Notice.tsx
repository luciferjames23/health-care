import Ionicons from '@expo/vector-icons/Ionicons';
import { StyleSheet, Text, View } from 'react-native';

import { radius, space, tones, type, type IconName } from '../ui';

const ICONS: Record<'success' | 'info' | 'danger', IconName> = {
  success: 'checkmark-circle',
  info: 'information-circle',
  danger: 'alert-circle',
};

/** A message about what just happened, or what to know. Read aloud when it appears. */
export function Notice({ text, tone = 'info' }: { text: string; tone?: keyof typeof ICONS }) {
  const { color, background } = tones[tone];
  return (
    <View style={[styles.box, { backgroundColor: background }]}>
      <Ionicons name={ICONS[tone]} color={color} size={22} />
      <Text accessibilityLiveRegion="polite" style={[styles.text, { color }]}>
        {text}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  box: { flexDirection: 'row', alignItems: 'center', gap: space.s, padding: space.m, borderRadius: radius.m },
  text: { ...type.body, flex: 1 },
});
