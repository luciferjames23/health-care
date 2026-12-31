import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';

import { api } from '../api/client';
import type { AppError } from '../api/errors';
import type { HospitalConfig } from '../api/types';
import { useSingleRequest } from '../auth/useSingleRequest';
import { getSavedHospital, saveHospital } from '../storage/hospitalConfig';
import { useSetBrand } from '../ui';
import { phoneNumber } from './contact';

interface HospitalState {
  /** From the server, or the last one saved on this phone. */
  config: HospitalConfig | null;
  /** Null when the hospital has none, or when it was never loaded. */
  emergencyPhone: string | null;
  error: AppError | null;
  /** Never rejects: failures end up in `error`. */
  reload: () => Promise<unknown>;
}

const HospitalContext = createContext<HospitalState | null>(null);

/** The hospital's details. They are kept on the phone, so that the emergency number works offline. */
export function HospitalProvider({ children }: { children: ReactNode }) {
  const { error, run } = useSingleRequest();
  const [config, setConfig] = useState<HospitalConfig | null>(null);
  const [savedPhone, setSavedPhone] = useState<string | null>(null);

  const reload = useCallback(
    () =>
      run(async () => {
        const { data } = await api.get<HospitalConfig>('/hospital/config');
        setConfig(data);
        await saveHospital(data);
      }),
    [run],
  );

  useEffect(() => {
    void getSavedHospital().then((saved) => {
      setSavedPhone(saved.emergencyPhone);
      setConfig((loaded) => loaded ?? saved.config); // the server's answer wins
    });
    void reload();
  }, [reload]);

  const setBrand = useSetBrand();
  useEffect(() => {
    if (config) setBrand(config.primary_color);
  }, [config, setBrand]);

  // The connection is often back when the user returns to the app.
  useEffect(() => {
    if (!error) return;
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'active') void reload();
    });
    return () => subscription.remove();
  }, [error, reload]);

  const emergencyPhone = phoneNumber(config ? config.emergency_phone : savedPhone);
  const value = useMemo(
    () => ({ config, emergencyPhone, error, reload }),
    [config, emergencyPhone, error, reload],
  );
  return <HospitalContext.Provider value={value}>{children}</HospitalContext.Provider>;
}

export function useHospital(): HospitalState {
  const value = useContext(HospitalContext);
  if (!value) throw new Error('useHospital must be used inside HospitalProvider');
  return value;
}
