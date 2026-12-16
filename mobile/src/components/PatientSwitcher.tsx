import { useState } from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { usePatients } from '../patients/PatientContext';
import { ActionButton, colors, LoadState } from './ui';

/** Header button with the chosen patient. Opens the list of the account's patients. */
export function PatientSwitcher() {
  const { patients, selected, select, reload, busy, error } = usePatients();
  const [open, setOpen] = useState(false);

  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Change patient"
        onPress={() => setOpen(true)}
        hitSlop={8}
        style={styles.trigger}
      >
        <Text numberOfLines={1} style={styles.triggerText}>
          {selected?.name ?? 'Patient'}
        </Text>
        <Text style={styles.arrow}>▾</Text>
      </Pressable>
      <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
        <View style={styles.backdrop}>
          <View style={styles.sheet}>
            <Text style={styles.title}>Choose a patient</Text>
            <LoadState
              loading={!patients && busy}
              error={patients ? null : error}
              empty={!patients?.length}
              emptyText="No patients found."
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
                      <Text style={styles.relationship}>{patient.relationship}</Text>
                    </Pressable>
                  );
                })}
              </ScrollView>
            </LoadState>
            <ActionButton title="Close" onPress={() => setOpen(false)} secondary />
          </View>
        </View>
      </Modal>
    </>
  );
}

const styles = StyleSheet.create({
  trigger: { flexDirection: 'row', alignItems: 'center', gap: 4, maxWidth: 170, marginRight: 12 },
  triggerText: { flexShrink: 1, color: colors.primary, fontSize: 15, fontWeight: '600' },
  arrow: { color: colors.primary, fontSize: 15 },
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
  sheet: { maxHeight: '80%', padding: 20, gap: 12, borderRadius: 12, backgroundColor: colors.card },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  option: { padding: 14, marginBottom: 8, borderRadius: 8, borderWidth: 1, borderColor: colors.border },
  chosen: { borderColor: colors.primary, backgroundColor: '#EFF6FF' },
  name: { color: colors.text, fontSize: 16, fontWeight: '600' },
  relationship: { color: colors.muted },
});
