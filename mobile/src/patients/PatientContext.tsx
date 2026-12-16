import { isAxiosError } from 'axios';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import { api } from '../api/client';
import type { AppError } from '../api/errors';
import type { Patient, PatientList } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { useSingleRequest } from '../auth/useSingleRequest';
import { getSelectedPatientId, saveSelectedPatientId } from '../storage/selectedPatient';

interface PatientState {
  /** The account's own patient first. Null until the first list has arrived. */
  patients: Patient[] | null;
  /** The patient every screen works with. Null only when there are no patients (yet). */
  selected: Patient | null;
  select: (patient: Patient) => void;
  /** Never rejects: failures end up in `error`. */
  reload: () => Promise<unknown>;
  /** Shows an added or changed patient on every screen at once, then loads the list again. */
  applyChange: (patient: Patient) => void;
  busy: boolean;
  error: AppError | null;
  /** When the list last came from GET /patients. Undefined while it is the login response. */
  updatedAt?: Date;
  /** Status and duration of the last request, for the development line. */
  debug: string | null;
}

const PatientContext = createContext<PatientState | null>(null);

export function PatientProvider({ children }: { children: ReactNode }) {
  const { signedIn, loginPatients } = useAuth();
  const { busy, error, run } = useSingleRequest();
  const [loaded, setLoaded] = useState<{ patients: Patient[]; at: Date } | null>(null);
  const [debug, setDebug] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const changes = useRef(0);

  const reload = useCallback(
    () =>
      run(async () => {
        const startedAt = Date.now();
        let status: number | string = 'no response';
        try {
          let response;
          let seen;
          do {
            seen = changes.current;
            response = await api.get<PatientList>('/patients');
          } while (seen !== changes.current); // an answer from before a change is out of date
          status = response.status;
          setLoaded({ patients: response.data.patients, at: new Date() });
        } catch (e) {
          if (isAxiosError(e) && e.response) status = e.response.status;
          throw e;
        } finally {
          setDebug(`${status}, ${Date.now() - startedAt} ms`);
        }
      }),
    [run],
  );

  // The login response already has the patients. After an app restart they have to be loaded.
  useEffect(() => {
    if (signedIn && !loginPatients) reload();
  }, [signedIn, loginPatients, reload]);

  useEffect(() => {
    // A choice made before the stored one was read wins.
    getSelectedPatientId().then((stored) => setSelectedId((current) => current ?? stored));
  }, []);

  const select = useCallback((patient: Patient) => {
    setSelectedId(patient.id);
    void saveSelectedPatientId(patient.id);
  }, []);

  const source = loaded?.patients ?? loginPatients;
  const patients = useMemo(
    () => source && [...source].sort((a, b) => Number(b.is_self) - Number(a.is_self)),
    [source],
  );
  // Falls back to the first one when the stored patient is not (or no longer) in this account.
  const selected = patients?.find((patient) => patient.id === selectedId) ?? patients?.[0] ?? null;
  const updatedAt = loaded?.at;

  const applyChange = useCallback(
    (patient: Patient) => {
      changes.current += 1;
      setLoaded((old) => {
        const list = old?.patients ?? loginPatients;
        if (!list) return old;
        const known = list.some(({ id }) => id === patient.id);
        return {
          patients: known ? list.map((item) => (item.id === patient.id ? patient : item)) : [...list, patient],
          at: new Date(),
        };
      });
      void reload(); // ignored while a request is running, which then loads the list again itself
    },
    [loginPatients, reload],
  );

  const value = useMemo(
    () => ({ patients, selected, select, reload, applyChange, busy, error, updatedAt, debug }),
    [patients, selected, select, reload, applyChange, busy, error, updatedAt, debug],
  );
  return <PatientContext.Provider value={value}>{children}</PatientContext.Provider>;
}

export function usePatients(): PatientState {
  const value = useContext(PatientContext);
  if (!value) throw new Error('usePatients must be used inside PatientProvider');
  return value;
}
