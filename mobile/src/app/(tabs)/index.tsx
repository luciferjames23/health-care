import { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { errorText } from '../../api/errors';
import { useAuth } from '../../auth/AuthContext';
import { ActionButton, colors } from '../../components/ui';
import { DEV_BUILD } from '../../config';
import { formatTime } from '../../formatDate';
import { EmergencyButton } from '../../hospital/EmergencyButton';
import { useHospital } from '../../hospital/HospitalContext';
import { useTranslate } from '../../i18n/LanguageContext';
import { relationshipName } from '../../patients/family';
import { usePatients } from '../../patients/PatientContext';
import { isLanguage, LANGUAGE_NAMES } from '../../storage/chatLanguage';
import { DevLine, useTheme } from '../../ui';

// A reload often takes about 100 ms, too short to notice, so the spinner stays at least this long.
const SPINNER_MS = 600;

export default function HomeScreen() {
  const t = useTranslate();
  const patients = usePatients();
  const [pulling, setPulling] = useState(false);
  const { config, error, reload } = useHospital();

  const pullToRefresh = async () => {
    setPulling(true);
    try {
      await Promise.all([
        patients.reload(),
        reload(),
        new Promise((resolve) => setTimeout(resolve, SPINNER_MS)),
      ]);
    } finally {
      setPulling(false);
    }
  };

  return (
    <View style={styles.screen}>
      {/* Above the list, so that it never scrolls away. */}
      <View style={styles.emergency}>
        <EmergencyButton />
      </View>
      <ScrollView
        testID="home-scroll"
        contentContainerStyle={styles.container}
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={pullToRefresh} />}
      >
        <Registered />
        {config ? (
          <>
            <Text style={[styles.title, { color: config.primary_color }]}>{config.name}</Text>
            <View style={styles.row}>
              <View style={[styles.swatch, { backgroundColor: config.primary_color }]} />
              <Text style={styles.text}>{config.primary_color}</Text>
            </View>
            <Text style={styles.heading}>{t('languages')}</Text>
            {config.languages.map(({ code, name }) => (
              <Text key={code} style={styles.text}>
                {isLanguage(code) ? LANGUAGE_NAMES[code] : name}
              </Text>
            ))}
          </>
        ) : error ? (
          <>
            <Text style={styles.error}>{errorText(error, t)}</Text>
            <ActionButton title={t('tryAgain')} onPress={() => void reload()} />
          </>
        ) : (
          <ActivityIndicator size="large" />
        )}
        <Patients />
      </ScrollView>
    </View>
  );
}

/** Once, after registering in the app. */
function Registered() {
  const { newPatientCode, clearNewPatientCode } = useAuth();
  const t = useTranslate();
  const { primary } = useTheme();
  if (!newPatientCode) return null;
  return (
    <View accessibilityLiveRegion="polite" style={[styles.registered, { borderColor: primary }]}>
      <Text style={styles.registeredText}>{t('registered', { id: newPatientCode })}</Text>
      <ActionButton title={t('close')} onPress={clearNewPatientCode} secondary />
    </View>
  );
}

function Patients() {
  const t = useTranslate();
  const { primary } = useTheme();
  const { patients, updatedAt, busy, error, debug, reload } = usePatients();
  const [lingering, setLingering] = useState(false);
  if (busy && !lingering) setLingering(true);
  useEffect(() => {
    if (busy) return;
    const timer = setTimeout(() => setLingering(false), SPINNER_MS);
    return () => clearTimeout(timer);
  }, [busy]);
  const spinning = busy || lingering;

  return (
    <>
      <Text style={styles.heading}>{t('patients')}</Text>
      {patients?.map((patient) => (
        <Text key={patient.id} style={styles.text}>
          {`${patient.name} - ${t(relationshipName(patient.relationship))}`}
        </Text>
      ))}
      {patients?.length === 0 && <Text style={styles.text}>{t('noPatients')}</Text>}
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('reloadPatients')}
        accessibilityState={{ disabled: busy, busy }}
        style={({ pressed }) => [styles.reload, { backgroundColor: primary }, (pressed || spinning) && styles.reloadDimmed]}
        onPress={() => void reload()}
        disabled={busy}
      >
        {spinning && <ActivityIndicator color="#FFFFFF" />}
        <Text style={styles.reloadText}>{t(spinning ? 'loading' : 'reloadPatients')}</Text>
      </Pressable>
      {/* Hidden while spinning, so it visibly comes back after every reload. */}
      {spinning ? null : error ? (
        <Text style={[styles.status, styles.error]}>{errorText(error, t)}</Text>
      ) : (
        updatedAt && <Text style={styles.status}>{t('updatedAt', { time: formatTime(t, updatedAt) })}</Text>
      )}
      {__DEV__ && (
        <DevLine>
          Last request: {debug ?? 'none'} | {updatedAt ? 'from server' : 'from login'} | Build {DEV_BUILD}
        </DevLine>
      )}
    </>
  );
}

// Every text has its own color: Android's default one turns white when the phone is in dark mode.
const styles = StyleSheet.create({
  screen: { flex: 1 },
  emergency: { paddingHorizontal: 24, paddingTop: 12 },
  container: { padding: 24, gap: 8 },
  registered: { padding: 16, gap: 12, borderRadius: 8, borderWidth: 1, backgroundColor: colors.card },
  registeredText: { color: colors.text, fontSize: 16, fontWeight: '600' },
  title: { fontSize: 26, fontWeight: '700' },
  text: { color: colors.text },
  heading: { color: colors.text, fontSize: 16, fontWeight: '600', marginTop: 16 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  swatch: { width: 28, height: 28, borderRadius: 6 },
  error: { color: '#B91C1C' },
  reload: {
    flexDirection: 'row',
    justifyContent: 'center',
    gap: 8,
    marginTop: 8,
    padding: 12,
    borderRadius: 8,
  },
  reloadDimmed: { opacity: 0.6 },
  reloadText: { flexShrink: 1, color: '#FFFFFF', fontWeight: '600', textAlign: 'center' },
  status: { color: colors.text, textAlign: 'center' },
});
