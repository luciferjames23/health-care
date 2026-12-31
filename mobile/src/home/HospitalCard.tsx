import Ionicons from '@expo/vector-icons/Ionicons';
import { StyleSheet, Text, View } from 'react-native';

import { filled, openDialler, openMap, phoneNumber } from '../hospital/contact';
import { useHospital } from '../hospital/HospitalContext';
import { useTranslate } from '../i18n/LanguageContext';
import { Button, Card, palette, SectionTitle, SkeletonCard, space, type, useTheme, type IconName } from '../ui';

/** What the hospital has not filled in is left out. */
export function HospitalCard() {
  const t = useTranslate();
  const { config, error } = useHospital();
  const address = filled(config?.address);
  const hours = filled(config?.opd_hours);
  const desk = phoneNumber(config?.support_phone);
  const map = filled(config?.map_url);
  const loading = !config && !error;
  if (!loading && !address && !hours && !desk && !map) return null;

  return (
    <>
      <SectionTitle>{t('hospitalInformation')}</SectionTitle>
      {loading ? (
        <SkeletonCard />
      ) : (
        <Card>
          {address && <Fact icon="location-outline" label={t('address')} value={address} />}
          {hours && <Fact icon="time-outline" label={t('opdHours')} value={hours} />}
          {(desk || map) && (
            <View style={styles.buttons}>
              {desk && (
                <View style={styles.button}>
                  <Button title={t('call')} icon="call-outline" onPress={() => void openDialler(desk, t)} />
                </View>
              )}
              {map && (
                <View style={styles.button}>
                  <Button title={t('openInMaps')} icon="map-outline" variant="secondary" onPress={() => void openMap(map, t)} />
                </View>
              )}
            </View>
          )}
        </Card>
      )}
    </>
  );
}

function Fact({ icon, label, value }: { icon: IconName; label: string; value: string }) {
  const { primary } = useTheme();
  return (
    <View style={styles.fact}>
      <Ionicons name={icon} color={primary} size={24} />
      <View style={styles.lines}>
        <Text style={styles.label}>{label}</Text>
        <Text style={styles.value}>{value}</Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  fact: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  lines: { flex: 1 },
  label: { ...type.small, color: palette.muted },
  value: { ...type.body, color: palette.text },
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s },
  button: { flexGrow: 1, minWidth: 130, maxWidth: '100%' },
});
