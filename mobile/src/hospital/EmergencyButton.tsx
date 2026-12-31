import Ionicons from '@expo/vector-icons/Ionicons';
import { useState } from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';

import { ConfirmDialog } from '../components/ConfirmDialog';
import { useLanguage } from '../i18n/LanguageContext';
import { numberText } from '../i18n/strings';
import { palette, radius, shadow, space, TOUCH, type } from '../ui';
import { NATIONAL_EMERGENCY, openDialler } from './contact';
import { useHospital } from './HospitalContext';

/** Asks first, then opens the dialler. Needs no connection. `small` is for a header. */
export function EmergencyButton({ small = false }: { small?: boolean }) {
  const { t, language } = useLanguage();
  const { emergencyPhone } = useHospital();
  const [open, setOpen] = useState(false);
  const number = emergencyPhone ?? NATIONAL_EMERGENCY;

  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('emergency')}
        onPress={() => setOpen(true)}
        style={({ pressed }) => [styles.button, small && styles.small, pressed && styles.pressed]}
      >
        <Ionicons name="call" color={palette.onPrimary} size={small ? 16 : 20} />
        <Text
          numberOfLines={1}
          adjustsFontSizeToFit
          minimumFontScale={0.7}
          maxFontSizeMultiplier={small ? 1.3 : undefined}
          style={[styles.text, small && styles.smallText]}
        >
          {t('emergency')}
        </Text>
      </Pressable>
      {open && (
        <ConfirmDialog
          title={t(emergencyPhone ? 'emergencyQuestion' : 'localEmergency')}
          text={numberText(number, language)}
          confirmTitle={t('callNow')}
          cancelTitle={t('cancel')}
          danger
          onConfirm={() => {
            setOpen(false);
            void openDialler(number, t);
          }}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

const styles = StyleSheet.create({
  button: {
    minHeight: TOUCH,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.s,
    paddingHorizontal: space.l,
    borderRadius: radius.m,
    backgroundColor: palette.danger,
    ...shadow,
  },
  small: { flexShrink: 1, gap: space.xs, paddingHorizontal: space.m, borderRadius: radius.pill },
  pressed: { opacity: 0.6 },
  text: { ...type.strong, flexShrink: 1, color: palette.onPrimary, fontWeight: '700' },
  smallText: { fontSize: 14 },
});
