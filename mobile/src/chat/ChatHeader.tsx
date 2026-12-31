import { StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { PatientSwitcher } from '../components/PatientSwitcher';
import { EmergencyButton } from '../hospital/EmergencyButton';
import { useTranslate } from '../i18n/LanguageContext';
import { palette, radius, space, type } from '../ui';
import { AssistantAvatar } from './AssistantAvatar';
import { LanguageSelector } from './LanguageSelector';

/** From this font scale on, the name needs the room of the avatar. */
const LARGE = 1.3;

/** `online` is false after the server could not be reached. */
export function ChatHeader({ online }: { online: boolean }) {
  const t = useTranslate();
  const { top } = useSafeAreaInsets();
  const { fontScale } = useWindowDimensions();
  return (
    <View style={[styles.header, { paddingTop: top + space.s }]}>
      <View style={styles.row}>
        {fontScale <= LARGE && <AssistantAvatar size={40} />}
        <View style={styles.name}>
          <Text accessibilityRole="header" maxFontSizeMultiplier={1.4} style={styles.title}>
            {t('assistantName')}
          </Text>
          <View style={styles.status}>
            <View style={[styles.dot, { backgroundColor: online ? palette.success : palette.muted }]} />
            <Text maxFontSizeMultiplier={1.4} style={styles.statusText}>
              {t(online ? 'online' : 'offline')}
            </Text>
          </View>
        </View>
        <View style={styles.emergency}>
          <EmergencyButton small />
        </View>
      </View>
      <View style={[styles.row, styles.between]}>
        <PatientSwitcher />
        <LanguageSelector />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    gap: space.s,
    paddingHorizontal: space.l,
    paddingBottom: space.s,
    borderBottomWidth: 1,
    borderColor: palette.divider,
    backgroundColor: palette.card,
  },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.s },
  between: { justifyContent: 'space-between' },
  name: { flex: 1 },
  title: { ...type.strong, color: palette.text, fontWeight: '700' },
  status: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  dot: { width: 8, height: 8, borderRadius: radius.pill },
  statusText: { ...type.small, flexShrink: 1, color: palette.muted },
  emergency: { flexShrink: 0, maxWidth: '45%' },
});
