import { useEffect, useState } from 'react';
import { ApiError, api } from './api';

interface FetchState<T> {
  path: string | null;
  key: string | null;
  data: T | null;
  error: string | null;
  status: number | null;
}

/**
 * Fetch JSON for a component. Re-fetches when `path` changes or `reload()` is called.
 * Data and errors are tied to the path they were fetched for, so navigating from
 * /product/1 to /product/2 never shows product 1 while product 2 loads.
 */
export function useFetch<T>(path: string) {
  const [version, setVersion] = useState(0);
  const key = `${path}#${version}`;
  const [state, setState] = useState<FetchState<T>>({ path: null, key: null, data: null, error: null, status: null });

  useEffect(() => {
    let cancelled = false;
    api<T>(path).then(
      (data) => !cancelled && setState({ path, key, data, error: null, status: null }),
      (e: Error) =>
        !cancelled &&
        setState({
          path,
          key,
          data: null,
          error: e.message,
          status: e instanceof ApiError ? e.status : null,
        }),
    );
    return () => {
      cancelled = true;
    };
  }, [path, key]);

  const current = state.path === path;
  return {
    data: current ? state.data : null,
    error: current ? state.error : null,
    errorStatus: current ? state.status : null,
    loading: state.key !== key,
    reload: () => setVersion((v) => v + 1),
  };
}
