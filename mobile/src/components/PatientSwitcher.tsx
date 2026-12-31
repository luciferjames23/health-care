import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { relationshipName } from '../patients/family';
import { usePatients } from '../patients/PatientContext';
import { Popup } from './Popup';
import { Chip, palette, radius, space, TOUCH, type, useTheme } from '../ui';
import { ActionButton, LoadState } from './ui';

/** Chip with the chosen patient. Opens the list of the account's patients. `wrap` shows all of a long name. */
export function PatientSwitcher({ wrap = false }: { wrap?: boolean }) {
  const t = useTranslate();
  const colors = useTheme();
  const { patients, selected, select, reload, busy, error } = usePatients();
  const [open, setOpen] = useState(false);

  return (
    <>
      <View style={wrap ? styles.whole : styles.trigger}>
        <Chip
          icon="people-outline"
          label={selected?.name ?? t('patient')}
          accessibilityLabel={t('changePatient')}
          onPress={() => setOpen(true)}
          opensList
          compact
          wrap={wrap}
        />
      </View>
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
                      style={[styles.option, chosen && { borderColor: colors.primary, backgroundColor: colors.primarySoft }]}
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
  // A long name does not push the title out of a header.
  trigger: { flexShrink: 1, maxWidth: 200 },
  whole: { flexShrink: 1, maxWidth: '100%' },
  sheet: { maxHeight: '80%', padding: space.l, gap: space.m, borderRadius: radius.l, backgroundColor: palette.card },
  title: { ...type.heading, color: palette.text },
  option: {
    minHeight: TOUCH,
    justifyContent: 'center',
    padding: space.m,
    marginBottom: space.s,
    borderRadius: radius.m,
    borderWidth: 1,
    borderColor: palette.border,
  },
  name: { ...type.strong, color: palette.text },
  relationship: { ...type.small, color: palette.muted },
});
