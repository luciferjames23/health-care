import { Redirect, useRouter } from 'expo-router';
import { useState } from 'react';
import { KeyboardAvoidingView, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { useTranslate } from '../account/AccountContext';
import { publicApi } from '../api/client';
import type { RegisterBody, RegisterResult } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { useSingleRequest } from '../auth/useSingleRequest';
import { Choice } from '../components/Choice';
import { DateField } from '../components/DateField';
import { ActionButton, colors } from '../components/ui';
import { InactiveRecord } from '../hospital/InactiveRecord';
import { isRtl, type TextKey } from '../i18n/strings';
import { checkRegistration, GENDERS, tidy, type MemberValues } from '../patients/family';
import { phoneLanguage, saveChatLanguage } from '../storage/chatLanguage';

// About the height of the status bar and title bar above this screen.
const HEADER_SPACE = 100;
const EMPTY: MemberValues = { firstName: '', lastName: '', dateOfBirth: '', gender: null, relationship: null };

const ERRORS: Record<string, TextKey> = {
  UNAUTHORIZED: 'registrationExpired',
  RATE_LIMITED: 'registrationLimit',
  VALIDATION_ERROR: 'registrationInvalid',
  NETWORK_ERROR: 'registrationOffline',
};

export default function RegisterScreen() {
  const { registrationToken } = useAuth();
  // Opened without a verified number, e.g. through a link.
  if (!registrationToken) return <Redirect href="/login" />;
  return <RegisterForm token={registrationToken} />;
}

/** A verified number without a patient: the details for a new hospital record. */
function RegisterForm({ token }: { token: string }) {
  const router = useRouter();
  const t = useTranslate();
  const { signIn } = useAuth();
  const { busy, error, run, clearError } = useSingleRequest();
  const [values, setValues] = useState(EMPTY);
  const [checked, setChecked] = useState(false);
  const errors = checkRegistration(values);

  const change = (part: Partial<MemberValues>) => {
    setValues((old) => ({ ...old, ...part }));
    clearError();
  };

  const save = () => {
    setChecked(true);
    const { gender, dateOfBirth } = values;
    if (Object.keys(errors).length || !gender) return;
    const body: RegisterBody = {
      first_name: tidy(values.firstName),
      last_name: tidy(values.lastName),
      date_of_birth: dateOfBirth,
      gender,
    };
    // After a lost answer the same token returns the same patient, so trying again is safe.
    void run(async () => {
      const { data } = await publicApi.post<RegisterResult>('/auth/register', body, {
        headers: { Authorization: `Bearer ${token}` },
      });
      await saveChatLanguage(phoneLanguage()); // sent to the new account after signing in
      await signIn(data, data.patient.patient_code);
    });
  };

  const cancel = () => (router.canGoBack() ? router.back() : router.replace('/login'));

  const fieldError = (field: keyof MemberValues) => {
    const key = checked && errors[field];
    return key ? <Text style={styles.error}>{t(key)}</Text> : null;
  };

  const nameField = (field: 'firstName' | 'lastName', label = t(field)) => (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <TextInput
        style={styles.input}
        accessibilityLabel={t(field)}
        autoCapitalize="words"
        autoCorrect={false}
        maxLength={60} // the server's limit
        value={values[field]}
        onChangeText={(text) => change({ [field]: text })}
        editable={!busy}
      />
      {fieldError(field)}
    </View>
  );

  return (
    <KeyboardAvoidingView
      style={[styles.screen, { direction: isRtl(phoneLanguage()) ? 'rtl' : 'ltr' }]}
      behavior="padding"
      keyboardVerticalOffset={HEADER_SPACE}
    >
      <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
        <Text style={styles.note}>{t('registrationNote')}</Text>
        {nameField('firstName')}
        {nameField('lastName', `${t('lastName')} ${t('optional')}`)}
        <View style={styles.field}>
          <Text style={styles.label}>{t('dateOfBirth')}</Text>
          <DateField
            label={t('dateOfBirth')}
            value={values.dateOfBirth}
            onChange={(dateOfBirth) => change({ dateOfBirth })}
            disabled={busy}
          />
          {fieldError('dateOfBirth')}
        </View>
        <Choice
          label={t('gender')}
          options={GENDERS}
          value={values.gender}
          onChange={(gender) => change({ gender })}
          disabled={busy}
        />
        {fieldError('gender')}
        {error?.error_code === 'RECORD_INACTIVE' && <InactiveRecord />}
        {error && error.error_code !== 'RECORD_INACTIVE' && (
          <Text accessibilityLiveRegion="polite" style={styles.error}>
            {error.error_code === 'NOT_REGISTERED' ? error.message : t(ERRORS[error.error_code] ?? 'registrationFailed')}
          </Text>
        )}
        <ActionButton title={t('register')} onPress={save} busy={busy} />
        <ActionButton title={t('cancel')} onPress={cancel} disabled={busy} secondary />
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  container: { padding: 24, gap: 14 },
  note: { color: colors.text, fontSize: 16 },
  field: { gap: 6 },
  label: { color: colors.muted },
  input: {
    padding: 14,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 16,
  },
  error: { color: colors.error },
});
