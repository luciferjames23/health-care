import { useCallback, useRef, useState } from 'react';

import { toApiError, type AppError } from '../api/errors';

/** Runs one request at a time (extra taps are ignored) and keeps its error for display. */
export function useSingleRequest() {
  const running = useRef(false); // state alone updates too late to stop a fast double tap
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<AppError | null>(null);

  const run = useCallback(async (action: () => Promise<void>): Promise<AppError | null> => {
    if (running.current) return null;
    running.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
      return null;
    } catch (e) {
      const appError = toApiError(e);
      setError(appError);
      return appError;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return { busy, error, run, clearError };
}
