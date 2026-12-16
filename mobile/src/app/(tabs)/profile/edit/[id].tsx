import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useRef } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../../../../account/AccountContext';
import { api } from '../../../../api/client';
import type { PatientDetail, PatientUpdate } from '../../../../api/types';
import { useGet } from '../../../../api/useGet';
import { useAppointmentChanges } from '../../../../appointments/ChangesContext';
import { colors, Detail, LoadState } from '../../../../components/ui';
import { toGender, type MemberValues } from '../../../../patients/family';
import { MemberForm } from '../../../../patients/MemberForm';
import { usePatients } from '../../../../patients/PatientContext';

export default function EditMemberScreen() {
  const router = useRouter();
  const id = Number(useLocalSearchParams<{ id: string }>().id);
  const { t } = useAccount();
  const { applyChange } = usePatients();
  const { changed } = useAppointmentChanges();
  const { data: patient, error, loading, reload } = useGet<PatientDetail>(id ? `/patients/${id}` : null);

  // Leaving this screen does not stop a request that was already sent.
  const open = useRef(false);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const save = async ({ firstName, lastName, dateOfBirth, gender }: MemberValues) => {
    if (!gender) return; // checked by the form
    const body: PatientUpdate = {
      first_name: firstName.trim(),
      last_name: lastName.trim(),
      date_of_birth: dateOfBirth,
      gender,
    };
    const { data } = await api.put<PatientDetail>(`/patients/${id}`, body);
    applyChange(data);
    changed(); // appointments show the name too
    if (open.current) router.dismissTo({ pathname: '/profile', params: { notice: 'saved' } });
  };

  return (
    <LoadState
      loading={loading}
      error={patient ? null : error}
      empty={!patient}
      emptyText={t('unknown')}
      onRetry={reload}
    >
      {patient?.is_self ? (
        <Text style={styles.message}>{t('onlyHospitalCanChange')}</Text>
      ) : (
        patient && (
          <MemberForm
            initial={{
              firstName: patient.first_name,
              lastName: patient.last_name,
              dateOfBirth: patient.date_of_birth ?? '',
              gender: toGender(patient.gender),
              relationship: null,
            }}
            editedId={patient.id}
            onSave={save}
          >
            <View>
              <Detail label={t('patientId')} value={patient.patient_code || String(patient.id)} />
              <Text style={styles.muted}>{t('patientIdFixed')}</Text>
            </View>
          </MemberForm>
        )
      )}
    </LoadState>
  );
}

const styles = StyleSheet.create({
  message: { padding: 24, color: colors.text, textAlign: 'center' },
  muted: { color: colors.muted },
});
