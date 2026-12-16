import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from './client';
import { toApiError, type AppError } from './errors';

interface Result<T> {
  key: string;
  data?: T;
  error?: AppError;
}

/**
 * Loads a URL when the screen opens, and again when the URL or `version` changes. Answers that arrive
 * late, for an earlier URL, are dropped. A null URL loads nothing.
 */
export function useGet<T>(url: string | null, version = '') {
  const key = `${url}#${version}`;
  const [result, setResult] = useState<Result<T> | null>(null);
  const [reloading, setReloading] = useState(false);
  const latest = useRef(0);

  const load = useCallback(async () => {
    if (!url) return;
    const id = ++latest.current;
    let next: Result<T>;
    try {
      next = { key, data: (await api.get<T>(url)).data };
    } catch (e) {
      next = { key, error: toApiError(e) };
    }
    if (id !== latest.current) return;
    setResult(next);
    setReloading(false);
  }, [url, key]);

  useEffect(() => {
    void load();
    return () => {
      latest.current += 1;
    };
  }, [load]);

  const reload = useCallback(() => {
    setReloading(true);
    void load();
  }, [load]);

  const current = result?.key === key ? result : null;
  return { data: current?.data, error: current?.error, loading: !!url && (!current || reloading), reload };
}
