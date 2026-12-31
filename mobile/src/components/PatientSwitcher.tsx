import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { relationshipName } from '../patients/family';
import { usePatients } from '../patients/PatientContext';
import { Popup } from './Popup';
import { ActionButton, colors, LoadState } from './ui';

/** Header button with the chosen patient. Opens the list of the account's patients. */
export function PatientSwitcher() {
  const t = useTranslate();
  const { patients, selected, select, reload, busy, error } = usePatients();
  const [open, setOpen] = useState(false);

  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('changePatient')}
        onPress={() => setOpen(true)}
        hitSlop={8}
        style={styles.trigger}
      >
        <Text numberOfLines={1} style={styles.triggerText}>
          {selected?.name ?? t('patient')}
        </Text>
        <Text style={styles.arrow}>▾</Text>
      </Pressable>
      <Popup visible={open} onClose={() => setOpen(false)}>
          <View style={styles.sheet}>
            <Text style={styles.title}>{t('choosePatient')}</Text>
            <LoadState
              loading={!patients && busy}
              error={patients ? null : error}
              empty={!patients?.length}
              emptyText={t('noPatients')}
              onRetry={() => void reload()}
            >
              <ScrollView>
                {patients?.map((patient) => {
                  const chosen = patient.id === selected?.id;
                  return (
                    <Pressable
                      key={patient.id}
                      accessibilityRole="radio"
                      accessibilityLabel={patient.name}
                      accessibilityState={{ checked: chosen }}
                      onPress={() => {
                        select(patient);
                        setOpen(false);
                      }}
                      style={[styles.option, chosen && styles.chosen]}
                    >
                      <Text style={styles.name}>{patient.name}</Text>
                      <Text style={styles.relationship}>{t(relationshipName(patient.relationship))}</Text>
                    </Pressable>
                  );
                })}
              </ScrollView>
            </LoadState>
            <ActionButton title={t('close')} onPress={() => setOpen(false)} secondary />
          </View>
      </Popup>
    </>
  );
}

const styles = StyleSheet.create({
  trigger: { flexDirection: 'row', alignItems: 'center', gap: 4, maxWidth: 170, marginEnd: 12 },
  triggerText: { flexShrink: 1, color: colors.primary, fontSize: 15, fontWeight: '600' },
  arrow: { color: colors.primary, fontSize: 15 },
  sheet: { maxHeight: '80%', padding: 20, gap: 12, borderRadius: 12, backgroundColor: colors.card },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  option: { padding: 14, marginBottom: 8, borderRadius: 8, borderWidth: 1, borderColor: colors.border },
  chosen: { borderColor: colors.primary, backgroundColor: '#EFF6FF' },
  name: { color: colors.text, fontSize: 16, fontWeight: '600' },
  relationship: { color: colors.muted },
});
