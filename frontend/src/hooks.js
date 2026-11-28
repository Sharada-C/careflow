import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";

/** Load JSON from the API. `path` may be null to skip. Reloads when the path changes. */
export function useApi(path, { every } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: Boolean(path) });
  const tick = useRef(0);

  const load = useCallback(async (quiet = false) => {
    if (!path) return;
    const id = ++tick.current;
    if (!quiet) setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const data = await api(path);
      if (id === tick.current) setState({ data, error: null, loading: false });
    } catch (error) {
      if (id === tick.current) setState((s) => ({ data: quiet ? s.data : null, error, loading: false }));
    }
  }, [path]);

  useEffect(() => {
    load();
    if (!every) return undefined;
    const timer = setInterval(() => load(true), every);
    return () => clearInterval(timer);
  }, [load, every]);

  return { ...state, reload: () => load() };
}
