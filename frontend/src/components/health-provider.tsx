"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { Health } from "@/lib/types";

interface HealthState {
  health: Health | null;
  /** Message when /health could not be fetched (backend down) or reported a problem. */
  error: string | null;
  loading: boolean;
  refresh: () => void;
}

const HealthContext = createContext<HealthState>({ health: null, error: null, loading: true, refresh: () => {} });

const INTERVAL_MS = 30_000;

/** Polls GET /health so every page can show backend availability and limits. */
export function HealthProvider({ children }: { children: React.ReactNode }) {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);

  const refresh = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    api
      .health(controller.signal)
      .then((h) => {
        setHealth(h);
        setError(null);
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        // /health answers 503 with a JSON body when the database is down.
        setError(e instanceof ApiError ? e.message : "Health check failed.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    const id = setTimeout(refresh, INTERVAL_MS);
    return () => {
      controller.abort();
      clearTimeout(id);
    };
  }, [tick, refresh]);

  return <HealthContext.Provider value={{ health, error, loading, refresh }}>{children}</HealthContext.Provider>;
}

export function useHealth() {
  return useContext(HealthContext);
}
