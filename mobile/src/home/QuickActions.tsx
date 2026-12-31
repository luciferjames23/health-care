import { useRouter } from 'expo-router';
import { Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';

import type { ChatLanguage } from '../api/types';
import { askAssistant } from '../chat/question';
import { useLanguage } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { IconBubble, palette, radius, SectionTitle, shadow, space, TOUCH, type IconName } from '../ui';

/**
 * The width of the longest word and of the longest label below, as a multiple of the font size, a little more than
 * measured. After a change of these labels: a word that is too long for its tile is broken, never cut off.
 */
const WIDTHS: Record<ChatLanguage, { word: number; label: number }> = {
  en: { word: 6.9, label: 9 },
  ta: { word: 13, label: 19.5 },
  hi: { word: 5, label: 10 },
  te: { word: 9.6, label: 17 },
  ml: { word: 12.6, label: 22 },
  kn: { word: 10.4, label: 17 },
  ur: { word: 5, label: 10 },
};
const FONT = 14;
const ICON = 18; // its bubble is twice as wide

/** 4 or 2 tiles in a row when every label fits on two lines without breaking a word, else 1. */
export function columns(language: ChatLanguage, screenWidth: number, fontScale: number): 4 | 2 | 1 {
  const size = FONT * fontScale;
  const { word, label } = WIDTHS[language];
  const fits = (width: number) => width >= word * size && 2 * width >= label * 1.15 * size;
  const grid = screenWidth - 2 * space.l;
  if (fits((grid - 3 * space.s) / 4 - 2 * space.xs)) return 4;
  if (fits((grid - space.s) / 2 - 2 * space.s - 2 * ICON - space.s)) return 2;
  return 1;
}

/** `patientId` is the chosen patient, when there is one. */
export function QuickActions({ patientId }: { patientId: number | undefined }) {
  const { t, language } = useLanguage();
  const router = useRouter();
  const { width, fontScale } = useWindowDimensions();
  const inRow = columns(language, width, fontScale);

  /** The chat shows records and bills. The quick reply works in every language; the server checks the access. */
  const ask = (section: 'rec_menu' | 'bl_bills', text: string) => {
    if (patientId) askAssistant({ patientId, text, quickReplyId: `${section}_${patientId}` });
    router.navigate('/chat');
  };

  const actions: { label: TextKey; icon: IconName; onPress: () => void }[] = [
    { label: 'bookAppointment', icon: 'add-circle-outline', onPress: () => router.navigate('/book') },
    { label: 'tabAppointments', icon: 'calendar-outline', onPress: () => router.navigate('/appointments') },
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
            style={({ pressed }) => [styles.tile, TILES[inRow], pressed && styles.pressed]}
          >
            <IconBubble name={icon} size={ICON} />
            <Text style={[styles.label, inRow === 4 ? styles.below : styles.beside]}>{t(label)}</Text>
          </Pressable>
        ))}
      </View>
    </>
  );
}

const styles = StyleSheet.create({
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s },
  tile: { flexGrow: 1, alignItems: 'center', gap: space.s, borderRadius: radius.m, backgroundColor: palette.card, ...shadow },
  // The basis is more than the width of one tile more would leave, so there are never more in a row.
  four: { flexBasis: '21%', justifyContent: 'center', gap: space.xs, paddingVertical: space.s, paddingHorizontal: space.xs },
  two: { flexBasis: '40%', minHeight: 64, flexDirection: 'row', padding: space.s },
  one: { flexBasis: '100%', minHeight: TOUCH, flexDirection: 'row', paddingVertical: space.xs, paddingHorizontal: space.m },
  pressed: { opacity: 0.6 },
  label: { fontSize: FONT, lineHeight: 20, fontWeight: '600', color: palette.text },
  below: { textAlign: 'center' },
  beside: { flex: 1 },
});
const TILES = { 4: styles.four, 2: styles.two, 1: styles.one };
