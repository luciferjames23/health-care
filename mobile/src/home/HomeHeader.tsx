import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { PatientSwitcher } from '../components/PatientSwitcher';
import { filled } from '../hospital/contact';
import { EmergencyButton } from '../hospital/EmergencyButton';
import { useHospital } from '../hospital/HospitalContext';
import { useTranslate } from '../i18n/LanguageContext';
import { usePatients } from '../patients/PatientContext';
import { Avatar, IconBubble, palette, radius, Skeleton, space, TOUCH, type } from '../ui';

const LOGO = 44;

/** Above the list, so that the emergency button never scrolls away. */
export function HomeHeader() {
  const t = useTranslate();
  const router = useRouter();
  const { top } = useSafeAreaInsets();
  const { config, error } = useHospital();
  const { patients } = usePatients();
  const own = patients?.find(({ is_self }) => is_self) ?? patients?.[0];

  return (
    <View style={[styles.header, { paddingTop: top + space.s }]}>
      <View style={styles.row}>
        <Logo key={config?.logo_url} url={filled(config?.logo_url)} />
        <View style={styles.name}>
          {config ? (
            <Text accessibilityRole="header" numberOfLines={2} style={styles.title}>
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
      <View style={[styles.row, styles.between]}>
        <PatientSwitcher />
        <EmergencyButton small />
      </View>
    </View>
  );
}

/** The hospital's logo, or an icon when there is none or it cannot be loaded. */
function Logo({ url }: { url: string | null }) {
  const [failed, setFailed] = useState(false);
  if (!url?.startsWith('https://') || failed) return <IconBubble name="medkit" size={LOGO / 2} />;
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
  logo: { width: LOGO, height: LOGO, borderRadius: radius.m },
  name: { flex: 1 },
  title: { ...type.heading, color: palette.text },
  profile: { minWidth: TOUCH, minHeight: TOUCH, alignItems: 'center', justifyContent: 'center' },
  pressed: { opacity: 0.6 },
});
