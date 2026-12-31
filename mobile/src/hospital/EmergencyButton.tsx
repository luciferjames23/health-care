import { useState } from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';

import { ConfirmDialog } from '../components/ConfirmDialog';
import { colors } from '../components/ui';
import { useLanguage } from '../i18n/LanguageContext';
import { numberText } from '../i18n/strings';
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
        hitSlop={small ? 8 : 0}
        onPress={() => setOpen(true)}
        style={({ pressed }) => [styles.button, small && styles.small, pressed && styles.pressed]}
      >
        <Text numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.7} style={[styles.text, small && styles.smallText]}>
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
  button: { alignItems: 'center', padding: 14, borderRadius: 8, backgroundColor: colors.error },
  small: { marginEnd: 10, paddingVertical: 6, paddingHorizontal: 10 },
  pressed: { opacity: 0.6 },
  text: { color: '#FFFFFF', fontSize: 17, fontWeight: '700' },
  smallText: { fontSize: 14 },
});
