import { useEffect, useState } from 'react';

import { publicApi } from '../api/client';
import type { HospitalConfig } from '../api/types';
import { API_BASE_URL } from '../config';
import { getSavedHospital, saveHospital } from '../storage/hospitalConfig';
import { useSetBrand } from '../ui';

/** For the screens before signing in: the hospital saved on this phone, else from the server, else null. */
export function usePublicHospital(): HospitalConfig | null {
  const [config, setConfig] = useState<HospitalConfig | null>(null);
  const setBrand = useSetBrand();
  useEffect(() => {
    let open = true;
    void (async () => {
      const saved = (await getSavedHospital()).config;
      if (open && saved) setConfig(saved);
      if (saved || !API_BASE_URL) return;
      try {
        const { data } = await publicApi.get<HospitalConfig>('/hospital/config');
        if (!open || !data?.name) return;
        setConfig(data);
        setBrand(data.primary_color);
        await saveHospital(data);
      } catch {
        // Only decoration: signing in works without it.
      }
    })();
    return () => {
      open = false;
    };
  }, [setBrand]);
  return config;
}
