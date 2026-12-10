import { useCallback, useEffect, useRef, useState } from "react";
import { asApiError, type ApiError } from "../api/client";

export type Loaded<T> = {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  /** Asks again. What is there stays until the answer comes. */
  reload: () => void;
  /** Takes an answer that came another way, such as that of a change. */
  set: (data: T) => void;
};

/**
 * Loads something, again whenever `key` changes; `null` loads nothing. An answer that comes after the
 * key has changed is dropped.
 */
export function useLoaded<T>(key: string | null, load: () => Promise<T>): Loaded<T> {
  const [state, setState] = useState<{
    key: string | null;
    data: T | null;
    error: ApiError | null;
  }>({
    key: null,
    data: null,
    error: null,
  });
  const [turn, setTurn] = useState(0);
  const latest = useRef(load);
  const wanted = useRef(key);
  // Counts the questions. An answer counts if none to a later question, nor a `set`, has come before it;
  // asking again while one is on its way does not make that one worthless.
  const asked = useRef(0);
  const answered = useRef(0);
  useEffect(() => {
    latest.current = load;
    wanted.current = key;
  });
  useEffect(() => {
    if (key === null) return;
    const mine = ++asked.current;
    const counts = () => {
      if (wanted.current !== key || mine <= answered.current) return false;
      answered.current = mine;
      return true;
    };
    latest.current().then(
      (data) => {
        if (counts()) setState({ key, data, error: null });
      },
      (error: unknown) => {
        if (counts())
          setState((old) => ({
            key,
            data: old.key === key ? old.data : null,
            error: asApiError(error),
          }));
      },
    );
  }, [key, turn]);
  const reload = useCallback(() => setTurn((n) => n + 1), []);
  const set = useCallback(
    (data: T) => {
      answered.current = asked.current;
      setState({ key, data, error: null });
    },
    [key],
  );
  const current = state.key === key;
  return {
    data: current ? state.data : null,
    error: current ? state.error : null,
    loading: key !== null && !current,
    reload,
    set,
  };
}

/** Runs something a person started, keeping its failure to show and whether it still runs. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const run = useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(asApiError(failure));
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, clear: useCallback(() => setError(null), []) };
}

/** A value in this browser's storage. */
export function useStored(key: string): [string | null, (value: string | null) => void] {
  const [value, setValue] = useState(() => localStorage.getItem(key));
  const store = useCallback(
    (next: string | null) => {
      if (next === null) localStorage.removeItem(key);
      else localStorage.setItem(key, next);
      setValue(next);
    },
    [key],
  );
  return [value, store];
}

/** State that this tab keeps when a part of the page is left, and when it is reloaded. */
export function useKept<T>(key: string, start: T): [T, (value: T | ((old: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => {
    const kept = sessionStorage.getItem(key);
    return kept === null ? start : (JSON.parse(kept) as T);
  });
  useEffect(() => {
    sessionStorage.setItem(key, JSON.stringify(value));
  }, [key, value]);
  return [value, setValue];
}

/** The part of the address after `#`, as its steps: `#/documents/42` is `["documents", "42"]`. */
export function useRoute(): string[] {
  const [hash, setHash] = useState(() => location.hash);
  useEffect(() => {
    const changed = () => setHash(location.hash);
    addEventListener("hashchange", changed);
    return () => removeEventListener("hashchange", changed);
  }, []);
  return hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
}
