import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';

interface Changes {
  /** Passed to useGet, so the list and the detail screen load again after a change. */
  version: string;
  /** Call after every cancel or reschedule request, also a failed one: it may still have been saved. */
  changed: () => void;
}

const ChangesContext = createContext<Changes | null>(null);

export function AppointmentChangesProvider({ children }: { children: ReactNode }) {
  const [count, setCount] = useState(0);
  const changed = useCallback(() => setCount((current) => current + 1), []);
  const value = useMemo(() => ({ version: String(count), changed }), [count, changed]);
  return <ChangesContext.Provider value={value}>{children}</ChangesContext.Provider>;
}

export function useAppointmentChanges(): Changes {
  const value = useContext(ChangesContext);
  if (!value) throw new Error('useAppointmentChanges must be used inside AppointmentChangesProvider');
  return value;
}
