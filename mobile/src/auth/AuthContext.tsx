import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

import { api, setSessionExpiredHandler } from '../api/client';
import type { OtpVerifyResult, Patient } from '../api/types';
import { deleteChatFiles } from '../chat/openFile';
import { unregisterPush } from '../notifications/push';
import { clearLanguage } from '../storage/chatLanguage';
import { clearSelectedPatientId } from '../storage/selectedPatient';
import { clearTokens, getTokens, saveTokens } from '../storage/tokens';

interface AuthState {
  /** True until the stored tokens have been read. */
  loading: boolean;
  signedIn: boolean;
  /** True when the server ended the session, so the sign-in screen can say why it opened. */
  sessionExpired: boolean;
  /** Patients from the login response. Null after an app restart: they are not stored on the phone. */
  loginPatients: Patient[] | null;
  /** For a verified number without a patient. Only kept in memory. */
  registrationToken: string | null;
  startRegistration: (token: string) => void;
  /** The patient ID to show once, after registering. */
  newPatientCode: string | null;
  clearNewPatientCode: () => void;
  signIn: (result: OtpVerifyResult, newPatientCode?: string | null) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [signedIn, setSignedIn] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [loginPatients, setLoginPatients] = useState<Patient[] | null>(null);

  const [registrationToken, setRegistrationToken] = useState<string | null>(null);
  const [newPatientCode, setNewPatientCode] = useState<string | null>(null);

  const endSession = useCallback((expired: boolean) => {
    setSignedIn(false);
    setSessionExpired(expired);
    setLoginPatients(null);
    setNewPatientCode(null);
    void clearSelectedPatientId();
    void clearLanguage();
    deleteChatFiles();
  }, []);

  useEffect(() => {
    getTokens().then((tokens) => {
      setSignedIn(!!tokens);
      setLoading(false);
    });
  }, []);

  // Only while signed in: an answer that arrives after signing out must not report an expired session.
  useEffect(() => {
    if (!signedIn) return;
    setSessionExpiredHandler(() => endSession(true));
    return () => setSessionExpiredHandler(() => {});
  }, [signedIn, endSession]);

  const signIn = useCallback(async (result: OtpVerifyResult, patientCode: string | null = null) => {
    await saveTokens(result);
    setLoginPatients(result.patients);
    setNewPatientCode(patientCode);
    setRegistrationToken(null);
    setSessionExpired(false);
    setSignedIn(true);
  }, []);

  const clearNewPatientCode = useCallback(() => setNewPatientCode(null), []);

  const signOut = useCallback(async () => {
    const revoke = async () => {
      const refresh_token = (await getTokens())?.refresh_token;
      if (refresh_token) await api.post('/auth/logout', { refresh_token }, { timeout: 5000 });
      return refresh_token;
    };
    // While still signed in: this phone stops getting the account's notifications.
    await unregisterPush();
    try {
      // Best effort: signing out must also work offline.
      const revoked = await revoke();
      // An expired access token makes the call above rotate the pair: revoke the new one too.
      if ((await getTokens())?.refresh_token !== revoked) await revoke();
    } catch {
      // The local tokens are removed below either way.
    }
    await clearTokens();
    endSession(false);
  }, [endSession]);

  const value = useMemo(
    () => ({
      loading, signedIn, sessionExpired, loginPatients, registrationToken, startRegistration: setRegistrationToken,
      newPatientCode, clearNewPatientCode, signIn, signOut,
    }),
    [
      loading, signedIn, sessionExpired, loginPatients, registrationToken, newPatientCode, clearNewPatientCode, signIn,
      signOut,
    ],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth must be used inside AuthProvider');
  return value;
}
