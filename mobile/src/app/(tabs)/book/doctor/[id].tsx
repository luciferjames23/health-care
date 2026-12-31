import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import { errorKey } from '../../../../api/errors';
import type { DoctorDetail } from '../../../../api/types';
import { useGet } from '../../../../api/useGet';
import { PersonSummary } from '../../../../components/PersonSummary';
import { Notice } from '../../../../components/Notice';
import { SlotPicker } from '../../../../components/SlotPicker';
import { LoadState } from '../../../../components/ui';
import { formatAmount } from '../../../../formatDate';
import { useTranslate } from '../../../../i18n/LanguageContext';
import { Card, space } from '../../../../ui';

/**
 * `rejected` is the error code when the confirm screen sent the user back to choose another time.
 * `attempt` then changes, which loads the dates and times again.
 */
type Params = { id: string; rejected?: string; attempt?: string };

export default function DoctorScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { id, rejected, attempt } = useLocalSearchParams<Params>();
  // The rejection that was already answered by choosing another time.
  const [handled, setHandled] = useState<string | undefined>();

  const doctor = useGet<DoctorDetail>(`/doctors/${encodeURIComponent(id)}`);

  const choose = (date: string, time: string) => {
    if (!doctor.data) return;
    setHandled(attempt);
    router.push({
      pathname: '/book/confirm',
      params: {
        doctorId: String(doctor.data.id),
        doctorName: doctor.data.name,
        department: doctor.data.department,
        date,
        time,
      },
    });
  };

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <LoadState loading={doctor.loading} error={doctor.error} empty={!doctor.data} emptyText="" onRetry={doctor.reload}>
        {doctor.data && <DoctorCard doctor={doctor.data} />}
        {!!rejected && attempt !== handled && <Notice tone="danger" text={t(errorKey(rejected))} />}

        <SlotPicker doctorId={id} version={attempt} onTime={choose} />
      </LoadState>
    </ScrollView>
  );
}

function DoctorCard({ doctor }: { doctor: DoctorDetail }) {
  const t = useTranslate();
  const lines = [
    doctor.department,
    [doctor.specialization, doctor.qualification].filter(Boolean).join(' · '),
    doctor.experience_years != null && t('yearsOfExperience', { count: doctor.experience_years }),
    doctor.consultation_fee != null && `${t('consultationFee')}: ${formatAmount(doctor.consultation_fee)}`,
  ];
  return (
    <Card>
      <PersonSummary name={doctor.name} lines={lines} />
    </Card>
  );
}

const styles = StyleSheet.create({ container: { padding: space.l, gap: space.m } });
