import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { publicApi } from '../api/client';
import { errorText } from '../api/errors';
import type { OtpRequestResult, OtpVerifyNewUser, OtpVerifyResult } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { CodeInput } from '../auth/CodeInput';
import { useSingleRequest } from '../auth/useSingleRequest';
import { FormScreen } from '../components/FormScreen';
import { Notice } from '../components/Notice';
import { filled } from '../hospital/contact';
import { HospitalLogo } from '../hospital/HospitalLogo';
import { InactiveRecord } from '../hospital/InactiveRecord';
import { usePublicHospital } from '../hospital/usePublicHospital';
import { useLanguage } from '../i18n/LanguageContext';
import { numberText } from '../i18n/strings';
import { getDeviceId } from '../storage/deviceId';
import { Button, palette, space, type } from '../ui';

type Params = { phone?: string; expiresAt?: string; resendAt?: string };

export default function OtpScreen() {
  const { phone, expiresAt, resendAt } = useLocalSearchParams<Params>();
  // Opened without the phone step, e.g. through a link.
  if (!phone || !Number(expiresAt) || !Number(resendAt)) return <Redirect href="/login" />;
  return <OtpForm phone={phone} firstExpiresAt={Number(expiresAt)} firstResendAt={Number(resendAt)} />;
}

function OtpForm({ phone, firstExpiresAt, firstResendAt }: { phone: string; firstExpiresAt: number; firstResendAt: number }) {
  const router = useRouter();
  const { t, language } = useLanguage();
  const hospital = usePublicHospital();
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
    <FormScreen
      aboveTabs={false}
      footer={
        <Button title={t('verify')} onPress={verify} loading={busy} disabled={ otp.length !== 6 || expiresIn === 0} />
      }
    >
      <View style={styles.logo}>
        <HospitalLogo url={filled(hospital?.logo_url)} name={hospital?.name} size={64} />
      </View>
      <Text style={styles.text}>{t('codeSentTo', { phone: numberText(phone, language) })}</Text>
      <CodeInput label={t('sixDigitCode')} value={otp} onChange={setOtp} disabled={busy} invalid={!!error || expiresIn === 0} />
      <Text style={[styles.text, styles.time]}>
        {expiresIn > 0 ? t('codeExpiresIn', { time: formatTime(expiresIn) }) : t('codeExpired')}
      </Text>
      {error?.error_code === 'RECORD_INACTIVE' ? (
        <InactiveRecord />
      ) : (
        error && <Notice tone="danger" text={errorText(error, t)} />
      )}
      <View style={styles.other}>
        <Button
          title={resendIn > 0 ? t('resendCodeIn', { seconds: resendIn }) : t('resendCode')}
          icon="refresh"
          onPress={resend}
          disabled={busy || resendIn > 0}
          variant="secondary"
        />
        <Button title={t('back')} onPress={goBack} disabled={busy} variant="text" />
      </View>
    </FormScreen>
  );
}

function secondsUntil(time: number, now: number): number {
  return Math.max(0, Math.ceil((time - now) / 1000));
}

function formatTime(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

const styles = StyleSheet.create({
  logo: { alignItems: 'center', marginTop: space.m },
  text: { ...type.body, color: palette.text, textAlign: 'center' },
  time: { color: palette.muted },
  other: { gap: space.s },
});
