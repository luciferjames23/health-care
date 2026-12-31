import { StyleSheet, Text, useWindowDimensions, View } from 'react-native';

import { IconBubble, palette, space, type, type IconName, type Tone } from '../../ui';

/** From this font scale on, a label and its value are below each other. */
const LARGE = 1.3;

interface CardHeaderProps {
  icon: IconName;
  title: string;
  /** Such as the name of the patient. */
  subtitle?: string;
  tone?: Tone;
}

/** The first line of every card in the chat. */
export function CardHeader({ icon, title, subtitle, tone }: CardHeaderProps) {
  return (
    <View style={styles.header}>
      <IconBubble name={icon} size={20} tone={tone} />
      <View style={styles.titles}>
        <Text style={styles.title}>{title}</Text>
        {!!subtitle && <Text style={styles.subtitle}>{subtitle}</Text>}
      </View>
    </View>
  );
}

/** A label with its value next to it. Both wrap. */
export function SummaryRow({ label, value }: { label: string; value: string }) {
  const { fontScale } = useWindowDimensions();
  const beside = fontScale <= LARGE;
  return (
    <View style={beside && styles.beside}>
      <Text style={[styles.label, beside && styles.labelBeside]}>{label}</Text>
      <Text selectable style={[styles.value, beside && styles.valueBeside]}>
        {value}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  titles: { flex: 1 },
  title: { ...type.strong, color: palette.text, fontWeight: '700' },
  subtitle: { ...type.small, color: palette.muted },
  beside: { flexDirection: 'row', alignItems: 'baseline', gap: space.m },
  label: { ...type.small, color: palette.muted },
  labelBeside: { flex: 2 },
  value: { ...type.strong, color: palette.text },
  valueBeside: { flex: 3 },
});
