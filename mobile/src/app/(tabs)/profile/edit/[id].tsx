import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useRef } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../../../../account/AccountContext';
import { api } from '../../../../api/client';
import { toApiError } from '../../../../api/errors';
import type { PatientDetail, PatientOpen, PatientUpdate } from '../../../../api/types';
import { useGet } from '../../../../api/useGet';
import { useAppointmentChanges } from '../../../../appointments/ChangesContext';
import { colors, Detail, LoadState } from '../../../../components/ui';
import { numberText } from '../../../../i18n/strings';
import { changedDetails, toGender, toRelationship, type MemberValues } from '../../../../patients/family';
import { MemberForm } from '../../../../patients/MemberForm';
import { usePatients } from '../../../../patients/PatientContext';
import { tones } from '../../../../ui';

/** The details of the signed-in patient or of a family member. */
export default function EditDetailsScreen() {
  const router = useRouter();
  const id = Number(useLocalSearchParams<{ id: string }>().id);
  const { t, language, phoneLast4, canEditSelf, busy: accountBusy, reload: reloadAccount } = useAccount();
  const { applyChange } = usePatients();
  const { changed } = useAppointmentChanges();
  const { data: patient, error, loading, reload } = useGet<PatientOpen>(id ? `/patients/${id}` : null);
  const isSelf = !!patient?.is_self;

  // Leaving this screen does not stop a request that was already sent.
  const open = useRef(false);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const save = async (values: MemberValues) => {
    if (!patient) return;
    const changes: PatientUpdate = changedDetails(values, patient);
    if (!Object.keys(changes).length) {
      router.dismissTo('/profile');
      return;
    }
    const send = isSelf ? api.patch<PatientDetail> : api.put<PatientDetail>;
    try {
      applyChange((await send(`/patients/${id}`, changes)).data);
    } catch (e) {
      // Switched off at the hospital meanwhile: hide the Edit button too.
      if (toApiError(e).error_code === 'SELF_EDIT_DISABLED') void reloadAccount();
      throw e;
    }
    changed(); // appointments show the name too
    if (open.current) router.dismissTo({ pathname: '/profile', params: { notice: 'saved' } });
  };

  return (
    <LoadState
      loading={loading || (isSelf && canEditSelf === null && accountBusy)}
      error={patient ? null : error}
      empty={!patient}
      emptyText={t('unknown')}
      onRetry={reload}
    >
      {isSelf && !canEditSelf ? (
        <Text style={styles.message}>{t('onlyHospitalCanChange')}</Text>
      ) : (
        patient && (
          <MemberForm
            initial={{
              firstName: patient.first_name,
              lastName: patient.last_name,
              dateOfBirth: patient.date_of_birth ?? '',
              gender: toGender(patient.gender),
              relationship: toRelationship(patient.relationship),
            }}
            editedId={patient.id}
            withRelationship={!isSelf}
            onSave={save}
          >
            <View style={styles.locked}>
              <Detail label={`🔒 ${t('patientId')}`} value={patient.patient_code || String(patient.id)} />
              {isSelf ? (
                <>
                  <Detail
                    label={`🔒 ${t('mobileNumber')}`}
                    value={phoneLast4 ? numberText(`•••••• ${phoneLast4}`, language) : t('unknown')}
                  />
                  <Text style={styles.muted}>{t('mobileNumberFixed')}</Text>
                </>
              ) : (
                <Text style={styles.muted}>{t('patientIdFixed')}</Text>
              )}
            </View>
            {patient.has_coming_appointment && <Text style={styles.note}>{t('deskSeesChanges')}</Text>}
          </MemberForm>
        )
      )}
    </LoadState>
  );
}

const styles = StyleSheet.create({
  message: { padding: 24, color: colors.text, textAlign: 'center' },
  locked: { padding: 14, gap: 8, borderRadius: 8, backgroundColor: '#E5E7EB' },
  muted: { color: colors.muted },
  note: { padding: 12, borderRadius: 8, backgroundColor: tones.info.background, color: colors.text },
});
