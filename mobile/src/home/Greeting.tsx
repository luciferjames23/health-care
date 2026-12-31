import { StyleSheet, Text } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { firstName } from '../patients/family';
import { usePatients } from '../patients/PatientContext';
import { palette, Skeleton, type } from '../ui';

/** By the phone's clock. */
export function greetingKey(hour: number): TextKey {
  return hour < 12 ? 'goodMorning' : hour < 17 ? 'goodAfternoon' : 'goodEvening';
}

/** Greets the owner of the account, also while another patient is chosen. */
export function Greeting() {
  const t = useTranslate();
  const { patients, error } = usePatients();
  const own = patients?.find(({ is_self }) => is_self) ?? patients?.[0];
  if (!own) return !patients && !error ? <Skeleton width="65%" height={28} /> : null;
  return (
    <Text accessibilityRole="header" style={styles.text}>
      {t(greetingKey(new Date().getHours()), { name: firstName(own.name) })}
    </Text>
  );
}

const styles = StyleSheet.create({ text: { ...type.title, color: palette.text } });
