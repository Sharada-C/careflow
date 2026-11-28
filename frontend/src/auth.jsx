import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, getToken, login as apiLogin, setToken } from "./api.js";

const AuthContext = createContext(null);
export const useAuth = () => useContext(AuthContext);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(!getToken());

  const signOut = useCallback(() => {
    if (getToken()) api("/api/auth/logout", { method: "POST" }).catch(() => {});
    setToken(null);
    setUser(null);
  }, []);

  useEffect(() => {
    if (!getToken()) return;
    api("/api/auth/me").then(setUser).catch(() => setToken(null)).finally(() => setReady(true));
  }, []);

  useEffect(() => {
    const onExpired = () => { setToken(null); setUser(null); };
    window.addEventListener("careflow:unauthorized", onExpired);
    return () => window.removeEventListener("careflow:unauthorized", onExpired);
  }, []);

  const signIn = useCallback(async (email, password) => {
    setToken(await apiLogin(email, password));
    setUser(await api("/api/auth/me"));
  }, []);

  const value = useMemo(() => ({ user, ready, signIn, signOut }), [user, ready, signIn, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
