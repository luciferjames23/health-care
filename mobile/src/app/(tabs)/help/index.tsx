import { useLocalSearchParams, useRouter } from 'expo-router';
import { useRef, type ComponentRef } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import { ActionButton, colors, Detail, LoadState } from '../../../components/ui';
import { filled, openDialler, openMap, phoneNumber } from '../../../hospital/contact';
import { EmergencyButton } from '../../../hospital/EmergencyButton';
import { useHospital } from '../../../hospital/HospitalContext';
import { numberText, type TextKey } from '../../../i18n/strings';

/** `notice` is set after asking for a call back. `section` scrolls to the hospital's details. */
type Params = { notice?: 'callback'; section?: 'hospital' };

export default function HelpScreen() {
  const router = useRouter();
  const { notice, section } = useLocalSearchParams<Params>();
  const { t, language } = useAccount();
  const { config, emergencyPhone, error, reload } = useHospital();

  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const hospitalAt = useRef(0);
  const showSection = () => {
    if (section === 'hospital') scroll.current?.scrollTo({ y: hospitalAt.current, animated: false });
  };

  const desk = phoneNumber(config?.support_phone);
  const map = filled(config?.map_url);
  const facilities = (config?.facilities ?? []).map(filled).filter((name) => name !== null);
  const details: [TextKey, string | null][] = [
    ['address', filled(config?.address)],
    ['opdHours', filled(config?.opd_hours)],
    ['visitingHours', filled(config?.visiting_hours)],
    ['facilities', facilities.join('\n') || null],
    ['frontDesk', desk],
    ['emergencyNumber', emergencyPhone],
  ];
  const known = details.filter((detail): detail is [TextKey, string] => detail[1] !== null);

  return (
    <ScrollView ref={scroll} contentContainerStyle={styles.container} onContentSizeChange={showSection}>
      {notice === 'callback' && (
        <Text accessibilityLiveRegion="polite" style={styles.notice}>
          {t('callbackSaved')}
        </Text>
      )}
      <EmergencyButton />

      <Text accessibilityRole="header" style={styles.heading}>
        {t('talkToStaff')}
      </Text>
      {desk && <ActionButton title={t('callFrontDesk')} subtitle={numberText(desk, language)} onPress={() => void openDialler(desk, t)} />}
      <ActionButton title={t('requestCallback')} onPress={() => router.push('/help/callback')} secondary />
      <ActionButton title={t('askInChat')} onPress={() => router.navigate('/chat')} secondary />

      <Text
        accessibilityRole="header"
        style={styles.heading}
        onLayout={({ nativeEvent }) => {
          hospitalAt.current = nativeEvent.layout.y;
          showSection();
        }}
      >
        {t('hospitalInformation')}
      </Text>
      <LoadState
        loading={!config && !error}
        error={config ? null : error}
        empty={!known.length && !map}
        emptyText={t('noHospitalInformation')}
        onRetry={() => void reload()}
      >
        <View style={styles.card}>
          {known.map(([label, value]) => (
            <Detail key={label} label={t(label)} value={numberText(value, language)} />
          ))}
          {map && <ActionButton title={t('openInMaps')} onPress={() => void openMap(map, t)} secondary />}
        </View>
      </LoadState>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: 16, gap: 12 },
  notice: { padding: 12, borderRadius: 8, backgroundColor: '#DCFCE7', color: '#166534' },
  heading: { marginTop: 8, color: colors.text, fontSize: 18, fontWeight: '700' },
  card: {
    gap: 12,
    padding: 16,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
});
