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

/**
 * Wrap a call so only one runs at a time: a second call made while the first is still in flight is
 * ignored. Returns { ok: true, data } or { ok: false, error }, or { skipped: true } when ignored.
 * Plain function (no React) so the double-click guard can be unit-tested.
 */
export function singleFlight() {
  let busy = false;
  return async (call) => {
    if (busy) return { skipped: true };
    busy = true;
    try {
      return { ok: true, data: await call() };
    } catch (error) {
      return { ok: false, error };
    } finally {
      busy = false;
    }
  };
}

/**
 * State for a button or form that changes something: `run(call)` executes it once at a time and
 * exposes `pending` (disable the controls) and `error` (show it). Never throws.
 */
export function useAction() {
  const guard = useRef(null);
  if (guard.current === null) guard.current = singleFlight();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);

  const run = useCallback(async (call) => {
    setError(null);
    setPending(true);
    const result = await guard.current(call);
    if (!result.skipped) {
      setPending(false);
      if (!result.ok) setError(result.error);
    }
    return result;
  }, []);

  return { run, pending, error, clearError: () => setError(null) };
}
