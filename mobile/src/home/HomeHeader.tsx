import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { PatientSwitcher } from '../components/PatientSwitcher';
import { filled } from '../hospital/contact';
import { EmergencyButton } from '../hospital/EmergencyButton';
import { useHospital } from '../hospital/HospitalContext';
import { useTranslate } from '../i18n/LanguageContext';
import { nameWords } from '../patients/family';
import { usePatients } from '../patients/PatientContext';
import { Avatar, IconBubble, palette, radius, Skeleton, space, TOUCH, type } from '../ui';

const LOGO = 44;
/** From this font scale on, the patient and the emergency button are below each other when they need the room. */
const LARGE = 1.3;

/** Above the list, so that the emergency button never scrolls away. */
export function HomeHeader() {
  const t = useTranslate();
  const router = useRouter();
  const { top } = useSafeAreaInsets();
  const { fontScale } = useWindowDimensions();
  const { config, error } = useHospital();
  const { patients } = usePatients();
  const own = patients?.find(({ is_self }) => is_self) ?? patients?.[0];

  return (
    <View style={[styles.header, { paddingTop: top + space.s }]}>
      <View style={styles.row}>
        <Logo key={config?.logo_url} url={filled(config?.logo_url)} name={config?.name} />
        <View style={styles.name}>
          {config ? (
            <Text accessibilityRole="header" maxFontSizeMultiplier={1.4} style={styles.title}>
              {config.name}
            </Text>
          ) : (
            !error && <Skeleton width="70%" height={20} />
          )}
        </View>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={t('openProfile')}
          onPress={() => router.navigate('/profile')}
          style={({ pressed }) => [styles.profile, pressed && styles.pressed]}
        >
          {own ? <Avatar name={own.name} size={44} /> : <IconBubble name="person" size={22} />}
        </Pressable>
      </View>
      <View style={[styles.row, styles.between, fontScale > LARGE && styles.wrap]}>
        <PatientSwitcher wrap />
        <View style={styles.emergency}>
          <EmergencyButton small />
        </View>
      </View>
    </View>
  );
}

/** The hospital's logo, or its initial when there is none or it cannot be loaded. */
function Logo({ url, name }: { url: string | null; name: string | undefined }) {
  const [failed, setFailed] = useState(false);
  if (!url?.startsWith('https://') || failed) {
    // Only before the name is known there is no initial either.
    return name ? <Avatar name={nameWords(name)[0] ?? name} size={LOGO} /> : <IconBubble name="medkit" size={LOGO / 2} />;
  }
  return (
    <Image
      testID="hospital-logo"
      accessibilityIgnoresInvertColors
      source={{ uri: url }}
      resizeMode="contain"
      onError={() => setFailed(true)}
      style={styles.logo}
    />
  );
}

const styles = StyleSheet.create({
  header: { gap: space.s, paddingHorizontal: space.l, paddingBottom: space.m, backgroundColor: palette.card },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  between: { justifyContent: 'space-between' },
  wrap: { flexWrap: 'wrap' },
  // A long name gives way, never the word on this button.
  emergency: { flexShrink: 0, maxWidth: '100%' },
  logo: { width: LOGO, height: LOGO, borderRadius: radius.m },
  name: { flex: 1 },
  title: { ...type.heading, color: palette.text },
  profile: { minWidth: TOUCH, minHeight: TOUCH, alignItems: 'center', justifyContent: 'center' },
  pressed: { opacity: 0.6 },
});
