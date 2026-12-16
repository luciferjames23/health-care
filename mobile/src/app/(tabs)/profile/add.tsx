import { useRouter } from 'expo-router';
import { useEffect, useRef } from 'react';

import { api } from '../../../api/client';
import type { DependentCreate, PatientDetail } from '../../../api/types';
import type { MemberValues } from '../../../patients/family';
import { MemberForm } from '../../../patients/MemberForm';
import { usePatients } from '../../../patients/PatientContext';

const EMPTY: MemberValues = { firstName: '', lastName: '', dateOfBirth: '', gender: null, relationship: null };

export default function AddMemberScreen() {
  const router = useRouter();
  const { applyChange } = usePatients();

  // Leaving this screen does not stop a request that was already sent.
  const open = useRef(false);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const add = async ({ firstName, lastName, dateOfBirth, gender, relationship }: MemberValues) => {
    if (!gender || !relationship) return; // checked by the form
    const body: DependentCreate = {
      first_name: firstName.trim(),
      last_name: lastName.trim(),
      date_of_birth: dateOfBirth,
      gender,
      relationship,
    };
    const { data, status } = await api.post<PatientDetail>('/patients/dependents', body);
    applyChange(data);
    // The server knew this person already and added nothing.
    if (status === 200) return 'alreadyAdded';
    if (open.current) router.dismissTo({ pathname: '/profile', params: { notice: 'added' } });
  };

  return <MemberForm initial={EMPTY} onSave={add} />;
}
