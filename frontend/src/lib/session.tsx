"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, type Me } from "@/lib/api";

type Session = { me: Me | null; loading: boolean; error: string | null; refresh: () => void };

const SessionContext = createContext<Session>({ me: null, loading: true, error: null, refresh: () => {} });

/** Who is signed in (GET /auth/me), shared by the shell, the login page and the account menu. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .me()
      .then((m) => {
        setMe(m);
        setError(null);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);
  useEffect(refresh, [refresh]);

  return <SessionContext.Provider value={{ me, loading, error, refresh }}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  return useContext(SessionContext);
}

/** True when the UI may show data: sign-in is off, or someone allowed is signed in. */
export function canView(me: Me | null): boolean {
  return !!me && (!me.auth_enabled || !!me.user);
}
