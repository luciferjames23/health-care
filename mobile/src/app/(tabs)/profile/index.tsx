import Constants from 'expo-constants';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { ActivityIndicator, Modal, Platform, ScrollView, StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import type { Patient } from '../../../api/types';
import { useAuth } from '../../../auth/AuthContext';
import { LanguagePicker } from '../../../components/LanguagePicker';
import { ActionButton, colors, Detail, LoadState, Row } from '../../../components/ui';
import { ageText, GENDERS, MAX_DEPENDENTS, relationshipLabel, toGender } from '../../../patients/family';
import { usePatients } from '../../../patients/PatientContext';
import { LANGUAGE_NAMES } from '../../../storage/chatLanguage';

const NOTICES = { added: 'memberAdded', saved: 'memberSaved' } as const;

/** Set after adding or editing a family member. */
type Params = { notice?: keyof typeof NOTICES };

function patientId(patient: Patient): string {
  return patient.patient_code || String(patient.id);
}

function buildNumber(): string {
  const { ios, android } = Constants.expoConfig ?? {};
  return String((Platform.OS === 'ios' ? ios?.buildNumber : android?.versionCode) ?? '-');
}

export default function ProfileScreen() {
  const router = useRouter();
  const { notice } = useLocalSearchParams<Params>();
  const { patients, reload, busy, error } = usePatients();
  const { t, language, languageSaved, busy: accountBusy, error: accountError } = useAccount();
  const [dialog, setDialog] = useState<'language' | 'signOut' | null>(null);

  const self = patients?.find((patient) => patient.is_self) ?? null;
  const family = patients?.filter((patient) => !patient.is_self) ?? [];
  const full = family.length >= MAX_DEPENDENTS;
  const closeDialog = () => setDialog(null);

  return (
    <ScrollView contentContainerStyle={styles.container}>
      {!!notice && notice in NOTICES && (
        <Text accessibilityLiveRegion="polite" style={styles.notice}>
          {t(NOTICES[notice])}
        </Text>
      )}
      <LoadState
        loading={!patients && !error}
        error={patients ? null : error}
        empty={!patients?.length}
        emptyText="No patients found."
        onRetry={() => void reload()}
      >
        {self && <SelfCard patient={self} />}
        <Text accessibilityRole="header" style={styles.heading}>
          {t('familyMembers')}
        </Text>
        {/* The last refresh failed, but the earlier list is still there. */}
        {error && (
          <>
            <Text style={styles.error}>{error.message}</Text>
            <ActionButton title="Try again" onPress={() => void reload()} busy={busy} secondary />
          </>
        )}
        {family.map((patient) => (
          <Row
            key={patient.id}
            title={patient.name}
            subtitle={[
              t(relationshipLabel(patient.relationship)),
              ageText(patient.date_of_birth, t),
              `${t('patientId')}: ${patientId(patient)}`,
            ].join(' · ')}
            onPress={() => router.push({ pathname: '/profile/edit/[id]', params: { id: String(patient.id) } })}
          />
        ))}
        {!family.length && <Text style={styles.muted}>{t('noFamilyMembers')}</Text>}
        {full ? (
          <Text style={styles.muted}>{t('familyLimit', { max: MAX_DEPENDENTS })}</Text>
        ) : (
          <ActionButton title={t('addFamilyMember')} onPress={() => router.push('/profile/add')} secondary />
        )}
      </LoadState>

      <View style={styles.gap} />
      <Row title={t('language')} subtitle={LANGUAGE_NAMES[language]} onPress={() => setDialog('language')} />
      {!languageSaved && !accountBusy && accountError && <Text style={styles.muted}>{t('languageNotSaved')}</Text>}
      <ActionButton title={t('signOut')} onPress={() => setDialog('signOut')} secondary />
      <Text style={styles.version}>
        {t('version', { version: Constants.expoConfig?.version ?? '-', build: buildNumber() })}
      </Text>

      <LanguagePicker visible={dialog === 'language'} onClose={closeDialog} />
      {dialog === 'signOut' && <SignOutDialog onClose={closeDialog} />}
    </ScrollView>
  );
}

function SelfCard({ patient }: { patient: Patient }) {
  const { t } = useAccount();
  const gender = GENDERS.find(({ value }) => value === toGender(patient.gender));
  return (
    <View style={styles.card}>
      <Detail label={t('name')} value={patient.name} />
      <Detail label={t('age')} value={ageText(patient.date_of_birth, t)} />
      <Detail label={t('gender')} value={gender ? t(gender.label) : t('unknown')} />
      <Detail label={t('patientId')} value={patientId(patient)} />
      <MobileNumber />
    </View>
  );
}

/** The app only gets the last 4 digits from the server. */
function MobileNumber() {
  const { t, phoneLast4, busy, error, reload } = useAccount();
  if (phoneLast4) return <Detail label={t('mobileNumber')} value={`•••••• ${phoneLast4}`} />;
  return (
    <View style={styles.number}>
      <Text style={styles.muted}>{t('mobileNumber')}</Text>
      {busy || !error ? (
        <ActivityIndicator accessibilityLabel="Loading" style={styles.spinner} />
      ) : (
        <>
          <Text style={styles.error}>{error.message}</Text>
          <ActionButton title="Try again" onPress={() => void reload()} secondary />
        </>
      )}
    </View>
  );
}

function SignOutDialog({ onClose }: { onClose: () => void }) {
  const { t } = useAccount();
  const { signOut } = useAuth();
  const [busy, setBusy] = useState(false);
  const close = () => {
    if (!busy) onClose();
  };
  return (
    <Modal visible transparent animationType="fade" onRequestClose={close}>
      <View style={styles.backdrop}>
        <View style={styles.sheet}>
          <Text style={styles.title}>{t('signOutQuestion')}</Text>
          <Text style={styles.text}>{t('signOutExplained')}</Text>
          <ActionButton
            title={t('signOutConfirm')}
            busy={busy}
            onPress={() => {
              setBusy(true);
              void signOut().finally(() => setBusy(false));
            }}
          />
          <ActionButton title={t('staySignedIn')} onPress={close} disabled={busy} secondary />
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  container: { padding: 16, gap: 10 },
  card: { padding: 16, gap: 12, borderRadius: 8, backgroundColor: colors.card },
  heading: { marginTop: 12, color: colors.text, fontSize: 18, fontWeight: '700' },
  notice: { color: '#166534', fontSize: 16, fontWeight: '600' },
  text: { color: colors.text },
  muted: { color: colors.muted },
  error: { color: colors.error },
  number: { gap: 6 },
  spinner: { alignSelf: 'flex-start' },
  gap: { height: 12 },
  version: { marginTop: 12, color: colors.muted, textAlign: 'center' },
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
  sheet: { padding: 20, gap: 12, borderRadius: 12, backgroundColor: colors.card },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
});
