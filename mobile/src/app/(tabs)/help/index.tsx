import { useLocalSearchParams, useRouter } from 'expo-router';
import { useRef, type ComponentRef } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import { SummaryRow } from '../../../components/CardParts';
import { Notice } from '../../../components/Notice';
import { ActionButton, LoadState } from '../../../components/ui';
import { filled, openDialler, openMap, phoneNumber } from '../../../hospital/contact';
import { EmergencyButton } from '../../../hospital/EmergencyButton';
import { useHospital } from '../../../hospital/HospitalContext';
import { numberText, type TextKey } from '../../../i18n/strings';
import { Card, ListGroup, ListRow, SectionTitle, space } from '../../../ui';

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
      {notice === 'callback' && <Notice tone="success" text={t('callbackSaved')} />}
      <EmergencyButton />

      <SectionTitle>{t('talkToStaff')}</SectionTitle>
      <ListGroup>
        {desk && (
          <ListRow
            flat
            icon="call-outline"
            title={t('callFrontDesk')}
            subtitle={numberText(desk, language)}
            onPress={() => void openDialler(desk, t)}
          />
        )}
        <ListRow flat icon="time-outline" title={t('requestCallback')} onPress={() => router.push('/help/callback')} />
        <ListRow flat icon="chatbubble-ellipses-outline" title={t('askInChat')} onPress={() => router.navigate('/chat')} />
      </ListGroup>

      <View
        onLayout={({ nativeEvent }) => {
          hospitalAt.current = nativeEvent.layout.y;
          showSection();
        }}
      >
        <SectionTitle>{t('hospitalInformation')}</SectionTitle>
      </View>
      <LoadState
        loading={!config && !error}
        error={config ? null : error}
        empty={!known.length && !map}
        emptyText={t('noHospitalInformation')}
        emptyIcon="business-outline"
        onRetry={() => void reload()}
      >
        <Card>
          {known.map(([label, value]) => (
            <SummaryRow key={label} label={t(label)} value={numberText(value, language)} />
          ))}
          {map && <ActionButton title={t('openInMaps')} icon="navigate-outline" onPress={() => void openMap(map, t)} secondary />}
        </Card>
      </LoadState>
    </ScrollView>
  );
}

const styles = StyleSheet.create({ container: { padding: space.l, paddingBottom: space.xxl, gap: space.m } });
