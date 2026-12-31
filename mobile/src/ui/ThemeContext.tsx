import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

import { getSavedHospital } from '../storage/hospitalConfig';
import { brandFrom, palette, type Brand } from './theme';

export type Colors = typeof palette & Brand;

interface ThemeState {
  colors: Colors;
  /** The primary colour of the hospital's config, once the server has sent it. */
  setBrand: (color: string | null) => void;
}

const colorsFrom = (brand: string | null): Colors => ({ ...palette, ...brandFrom(brand) });

const ThemeContext = createContext<ThemeState>({ colors: colorsFrom(null), setBrand: () => {} });

/** Starts with the colour that was saved on this phone, so that the sign-in screens have it too. */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [brand, setBrand] = useState<string | null>(null);

  useEffect(() => {
    void getSavedHospital().then(({ config }) => setBrand((loaded) => loaded ?? config?.primary_color ?? null));
  }, []);

  const value = useMemo(() => ({ colors: colorsFrom(brand), setBrand }), [brand]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): Colors {
  return useContext(ThemeContext).colors;
}

export function useSetBrand(): ThemeState['setBrand'] {
  return useContext(ThemeContext).setBrand;
}
