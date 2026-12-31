import Constants from 'expo-constants';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { ActivityIndicator, Linking, Platform, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import { errorText } from '../../../api/errors';
import type { Patient } from '../../../api/types';
import { useAuth } from '../../../auth/AuthContext';
import { ConfirmDialog } from '../../../components/ConfirmDialog';
import { LanguagePicker } from '../../../components/LanguagePicker';
import { ActionButton, colors, Detail, LoadState, Row } from '../../../components/ui';
import { askPermission, permission, pushSupported, registerPush, unregisterPush } from '../../../notifications/push';
import { numberText } from '../../../i18n/strings';
import { ageText, GENDERS, relationshipLabel, toGender } from '../../../patients/family';
import { MAX_DEPENDENTS } from '../../../patients/limits';
import { usePatients } from '../../../patients/PatientContext';
import { LANGUAGE_NAMES } from '../../../storage/chatLanguage';
import { DevLine, useTheme } from '../../../ui';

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
  const edit = ({ id }: Patient) =>
    router.push({ pathname: '/profile/edit/[id]', params: { id: String(id) } });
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
        emptyText={t('noPatients')}
        onRetry={() => void reload()}
      >
        {self && <SelfCard patient={self} onEdit={() => edit(self)} />}
        <Text accessibilityRole="header" style={styles.heading}>
          {t('familyMembers')}
        </Text>
        {/* The last refresh failed, but the earlier list is still there. */}
        {error && (
          <>
            <Text style={styles.error}>{errorText(error, t)}</Text>
            <ActionButton title={t('tryAgain')} onPress={() => void reload()} busy={busy} secondary />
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
            onPress={() => edit(patient)}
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
      <NotificationsSwitch />
      <ActionButton title={t('signOut')} onPress={() => setDialog('signOut')} secondary />
      {__DEV__ && (
        <DevLine>{t('version', { version: Constants.expoConfig?.version ?? '-', build: buildNumber() })}</DevLine>
      )}

      <LanguagePicker visible={dialog === 'language'} onClose={closeDialog} />
      {dialog === 'signOut' && <SignOutDialog onClose={closeDialog} />}
    </ScrollView>
  );
}

function SelfCard({ patient, onEdit }: { patient: Patient; onEdit: () => void }) {
  const { t, canEditSelf } = useAccount();
  const gender = GENDERS.find(({ value }) => value === toGender(patient.gender));
  return (
    <View style={styles.card}>
      <Detail label={t('name')} value={patient.name} />
      <Detail label={t('age')} value={ageText(patient.date_of_birth, t)} />
      <Detail label={t('gender')} value={gender ? t(gender.label) : t('unknown')} />
      <Detail label={t('patientId')} value={patientId(patient)} />
      <MobileNumber />
      {canEditSelf && <ActionButton title={t('edit')} onPress={onEdit} secondary />}
    </View>
  );
}

/** The app only gets the last 4 digits from the server. */
function MobileNumber() {
  const { t, language, phoneLast4, busy, error, reload } = useAccount();
  if (phoneLast4) return <Detail label={t('mobileNumber')} value={numberText(`•••••• ${phoneLast4}`, language)} />;
  return (
    <View style={styles.number}>
      <Text style={styles.muted}>{t('mobileNumber')}</Text>
      {busy || !error ? (
        <ActivityIndicator accessibilityLabel={t('loading')} style={styles.spinner} />
      ) : (
        <>
          <Text style={styles.error}>{errorText(error, t)}</Text>
          <ActionButton title={t('tryAgain')} onPress={() => void reload()} secondary />
        </>
      )}
    </View>
  );
}

/** On: the server setting is on and the phone allows notifications. */
function NotificationsSwitch() {
  const { primary } = useTheme();
  const { t, notificationsEnabled, saveNotifications } = useAccount();
  const [allowed, setAllowed] = useState<Awaited<ReturnType<typeof permission>> | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    void permission().then(setAllowed);
  }, []);

  const supported = pushSupported();
  const on = !!notificationsEnabled && (!supported || allowed === 'granted');
  const change = async (next: boolean) => {
    setBusy(true);
    setFailed(false);
    try {
      if (next && supported && allowed !== 'granted') {
        // The patient asks for it here, so the phone's question may be shown even after an earlier "Not now".
        const granted = await askPermission();
        setAllowed(await permission());
        if (!granted) return;
      }
      await saveNotifications(next);
      if (next) await registerPush();
      else await unregisterPush();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <View style={styles.switchRow}>
      <View style={styles.switchText}>
        <Text style={styles.switchTitle}>{t('notifications')}</Text>
        {!supported && <Text style={styles.muted}>{t('notificationsUnavailable')}</Text>}
        {supported && allowed === 'denied' && (
          <>
            <Text style={styles.muted}>{t('notificationsBlocked')}</Text>
            <Text accessibilityRole="link" style={[styles.link, { color: primary }]} onPress={() => void Linking.openSettings()}>
              {t('openSettings')}
            </Text>
          </>
        )}
        {failed && <Text style={styles.error}>{t('notificationsNotSaved')}</Text>}
      </View>
      {busy || notificationsEnabled === null ? (
        <ActivityIndicator accessibilityLabel={t('loading')} />
      ) : (
        <Switch
          accessibilityLabel={t('notifications')}
          value={on}
          disabled={supported && allowed === 'denied' && !on}
          onValueChange={(next) => void change(next)}
        />
      )}
    </View>
  );
}

function SignOutDialog({ onClose }: { onClose: () => void }) {
  const { t } = useAccount();
  const { signOut } = useAuth();
  const [busy, setBusy] = useState(false);
  return (
    <ConfirmDialog
      title={t('signOutQuestion')}
      text={t('signOutExplained')}
      confirmTitle={t('signOutConfirm')}
      cancelTitle={t('staySignedIn')}
      busy={busy}
      onConfirm={() => {
        setBusy(true);
        void signOut().finally(() => setBusy(false));
      }}
      onClose={onClose}
    />
  );
}

const styles = StyleSheet.create({
  container: { padding: 16, gap: 10 },
  card: { padding: 16, gap: 12, borderRadius: 8, backgroundColor: colors.card },
  heading: { marginTop: 12, color: colors.text, fontSize: 18, fontWeight: '700' },
  notice: { color: '#166534', fontSize: 16, fontWeight: '600' },
  muted: { color: colors.muted },
  error: { color: colors.error },
  number: { gap: 6 },
  spinner: { alignSelf: 'flex-start' },
  gap: { height: 12 },
  switchRow: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: 8, backgroundColor: colors.card },
  switchText: { flex: 1, gap: 4 },
  switchTitle: { color: colors.text, fontSize: 16, fontWeight: '600' },
  link: { fontWeight: '600' },
});
