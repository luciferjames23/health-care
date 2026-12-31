import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
} from 'react-native';

import { publicApi } from '../api/client';
import { errorText } from '../api/errors';
import type { OtpRequestResult, OtpVerifyNewUser, OtpVerifyResult } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { onlyDigits } from '../auth/phone';
import { useSingleRequest } from '../auth/useSingleRequest';
import { ActionButton } from '../components/ui';
import { InactiveRecord } from '../hospital/InactiveRecord';
import { useTranslate } from '../i18n/LanguageContext';
import { getDeviceId } from '../storage/deviceId';

// About the height of the status bar and title bar above this screen.
const HEADER_SPACE = 100;

type Params = { phone?: string; expiresAt?: string; resendAt?: string };

export default function OtpScreen() {
  const { phone, expiresAt, resendAt } = useLocalSearchParams<Params>();
  // Opened without the phone step, e.g. through a link.
  if (!phone || !Number(expiresAt) || !Number(resendAt)) return <Redirect href="/login" />;
  return <OtpForm phone={phone} firstExpiresAt={Number(expiresAt)} firstResendAt={Number(resendAt)} />;
}

function OtpForm({ phone, firstExpiresAt, firstResendAt }: { phone: string; firstExpiresAt: number; firstResendAt: number }) {
  const router = useRouter();
  const t = useTranslate();
  const { signIn, startRegistration } = useAuth();
  const { busy, error, run } = useSingleRequest();
  const [otp, setOtp] = useState('');
  // Points in time rather than counters, so the countdown stays right while the app is in the background.
  const [expiresAt, setExpiresAt] = useState(firstExpiresAt);
  const [resendAt, setResendAt] = useState(firstResendAt);
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const expiresIn = secondsUntil(expiresAt, now);
  const resendIn = secondsUntil(resendAt, now);

  const verify = () =>
    run(async () => {
      const device_id = await getDeviceId();
      const { data } = await publicApi.post<OtpVerifyResult | OtpVerifyNewUser>('/auth/otp/verify', {
        phone,
        otp,
        device_id,
      });
      if ('is_new_user' in data) {
        startRegistration(data.registration_token);
        router.replace('/register'); // the code is used, so "back" goes to the phone screen
      } else {
        await signIn(data);
      }
    });

  const resend = async () => {
    const failure = await run(async () => {
      const { data } = await publicApi.post<OtpRequestResult>('/auth/otp/request', { phone });
      const sentAt = Date.now();
      setOtp('');
      setNow(sentAt);
      setExpiresAt(sentAt + data.expires_in * 1000);
      setResendAt(sentAt + data.resend_after * 1000);
    });
    if (failure?.retryAfter) setResendAt(Date.now() + failure.retryAfter * 1000);
  };

  const goBack = () => (router.canGoBack() ? router.back() : router.replace('/login'));

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={HEADER_SPACE}>
      <ScrollView style={styles.screen} contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
        <Text style={styles.text}>{t('codeSentTo', { phone })}</Text>
        <TextInput
          style={styles.input}
          accessibilityLabel={t('sixDigitCode')}
          placeholder="000000"
          placeholderTextColor="#6B7280"
          keyboardType="number-pad"
          textContentType="oneTimeCode"
          autoComplete={Platform.OS === 'android' ? 'sms-otp' : 'one-time-code'}
          autoFocus
          value={otp}
          onChangeText={(text) => setOtp(onlyDigits(text).slice(0, 6))}
          editable={!busy}
        />
        <Text style={styles.text}>
          {expiresIn > 0 ? t('codeExpiresIn', { time: formatTime(expiresIn) }) : t('codeExpired')}
        </Text>
        {error?.error_code === 'RECORD_INACTIVE' ? (
          <InactiveRecord />
        ) : (
          error && <Text style={styles.error}>{errorText(error, t)}</Text>
        )}
        <ActionButton title={t('verify')} onPress={verify} disabled={busy || otp.length !== 6 || expiresIn === 0} />
        <ActionButton
          title={resendIn > 0 ? t('resendCodeIn', { seconds: resendIn }) : t('resendCode')}
          onPress={resend}
          disabled={busy || resendIn > 0}
          secondary
        />
        <ActionButton title={t('back')} onPress={goBack} disabled={busy} secondary />
        {busy && <ActivityIndicator />}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

function secondsUntil(time: number, now: number): number {
  return Math.max(0, Math.ceil((time - now) / 1000));
}

function formatTime(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: '#F3F4F6' },
  container: { padding: 24, gap: 12 },
  text: { color: '#111827', fontSize: 16 },
  input: {
    borderWidth: 1,
    borderColor: '#6B7280',
    backgroundColor: '#FFFFFF',
    color: '#111827',
    borderRadius: 8,
    padding: 12,
    fontSize: 24,
    letterSpacing: 8,
    textAlign: 'center',
    direction: 'ltr',
  },
  error: { color: '#B91C1C' },
});
