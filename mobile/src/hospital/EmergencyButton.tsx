import { useState } from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';

import { useAccount } from '../account/AccountContext';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { colors } from '../components/ui';
import { NATIONAL_EMERGENCY, openDialler } from './contact';
import { useHospital } from './HospitalContext';

/** Asks first, then opens the dialler. Needs no connection. `small` is for a header. */
export function EmergencyButton({ small = false }: { small?: boolean }) {
  const { t } = useAccount();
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
        <Text numberOfLines={1} style={[styles.text, small && styles.smallText]}>
          {t('emergency')}
        </Text>
      </Pressable>
      {open && (
        <ConfirmDialog
          title={t(emergencyPhone ? 'emergencyQuestion' : 'localEmergency')}
          text={number}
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
