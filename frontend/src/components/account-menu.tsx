"use client";

import { useEffect, useState } from "react";
import { api, type Me } from "@/lib/api";

/** Shows who is signed in. Only relevant when GitHub sign-in is configured on the server. */
export function AccountMenu() {
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    api
      .me()
      .then(setMe)
      .catch(() => setMe(null));
  }, []);

  if (!me) return null;
  if (!me.auth_enabled) {
    return <p className="px-3 text-xs text-slate-400">Local mode · no sign-in</p>;
  }
  if (!me.user) {
    return (
      <a
        href={api.loginUrl}
        className="block rounded-md bg-slate-900 px-3 py-2 text-center text-xs text-white dark:bg-slate-100 dark:text-slate-900"
      >
        Sign in with GitHub
      </a>
    );
  }
  return (
    <form action={api.logoutUrl} method="post" className="flex items-center gap-2 px-3 text-xs text-slate-500">
      <span className="truncate">@{me.user}</span>
      <button type="submit" className="ml-auto hover:underline">
        Sign out
      </button>
    </form>
  );
}
