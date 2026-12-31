import { useRouter } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { askAssistant } from '../chat/question';
import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { IconBubble, palette, radius, SectionTitle, shadow, space, type, type IconName } from '../ui';

/** `patientId` is the chosen patient, when there is one. */
export function QuickActions({ patientId }: { patientId: number | undefined }) {
  const t = useTranslate();
  const router = useRouter();

  /** The chat shows records and bills. The quick reply works in every language; the server checks the access. */
  const ask = (section: 'rec_menu' | 'bl_bills', text: string) => {
    if (patientId) askAssistant({ patientId, text, quickReplyId: `${section}_${patientId}` });
    router.navigate('/chat');
  };

  const actions: { label: TextKey; icon: IconName; onPress: () => void }[] = [
    { label: 'bookAppointment', icon: 'add-circle-outline', onPress: () => router.navigate('/book') },
    { label: 'myAppointments', icon: 'calendar-outline', onPress: () => router.navigate('/appointments') },
    { label: 'findDoctor', icon: 'search', onPress: () => router.navigate('/book/doctors', { withAnchor: true }) },
    { label: 'askTheAssistant', icon: 'chatbubble-ellipses-outline', onPress: () => router.navigate('/chat') },
    { label: 'healthRecords', icon: 'document-text-outline', onPress: () => ask('rec_menu', t('healthRecords')) },
    { label: 'bills', icon: 'receipt-outline', onPress: () => ask('bl_bills', t('bills')) },
    {
      label: 'hospitalInfo',
      icon: 'business-outline',
      onPress: () => router.navigate({ pathname: '/help', params: { section: 'hospital' } }),
    },
    { label: 'talkToStaff', icon: 'headset-outline', onPress: () => router.navigate('/help') },
  ];

  return (
    <>
      <SectionTitle>{t('quickActions')}</SectionTitle>
      <View style={styles.grid}>
        {actions.map(({ label, icon, onPress }) => (
          <Pressable
            key={label}
            accessibilityRole="button"
            accessibilityLabel={t(label)}
            onPress={onPress}
            style={({ pressed }) => [styles.tile, pressed && styles.pressed]}
          >
            <IconBubble name={icon} size={28} />
            <Text style={styles.label}>{t(label)}</Text>
          </Pressable>
        ))}
      </View>
    </>
  );
}

const styles = StyleSheet.create({
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: space.m },
  tile: {
    // Two in a row: with the gap there is no room for a third.
    flexBasis: '40%',
    flexGrow: 1,
    alignItems: 'center',
    gap: space.s,
    padding: space.l,
    borderRadius: radius.l,
    backgroundColor: palette.card,
    ...shadow,
  },
  pressed: { opacity: 0.6 },
  label: { ...type.strong, color: palette.text, textAlign: 'center' },
});
