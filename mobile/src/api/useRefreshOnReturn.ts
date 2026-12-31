import { useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef } from 'react';

/** Refreshes when the user comes back to the screen. The first time, the screen loads by itself. */
export function useRefreshOnReturn(refresh: () => Promise<void>) {
  const current = useRef(refresh);
  useEffect(() => {
    current.current = refresh;
  }, [refresh]);

  const opened = useRef(false);
  useFocusEffect(
    useCallback(() => {
      if (opened.current) void current.current();
      opened.current = true;
    }, []),
  );
}
