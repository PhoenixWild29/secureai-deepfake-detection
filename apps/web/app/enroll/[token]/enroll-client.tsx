"use client";

import { startRegistration } from "@simplewebauthn/browser";
import { useEffect, useState } from "react";
import {
  completeEnroll,
  fetchEnrollOptions,
  fetchPublicEnroll,
  type PublicEnroll,
} from "../../../lib/verify";

export function EnrollClient({ apiUrl, token }: { apiUrl: string; token: string }) {
  const [info, setInfo] = useState<PublicEnroll | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const next = await fetchPublicEnroll(apiUrl, token);
        if (!cancelled) {
          setInfo(next);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "Invalid enroll link.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [apiUrl, token]);

  async function onEnroll() {
    setPending(true);
    setError(null);
    try {
      const options = await fetchEnrollOptions(apiUrl, token);
      const credential = await startRegistration({ optionsJSON: options as never });
      const next = await completeEnroll(apiUrl, token, credential as never);
      setInfo(next);
      setDone(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Passkey enrollment failed.");
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="verify-public">
      <p className="kicker">SecureAI Verify</p>
      <h1>Enroll passkey</h1>
      {error ? <p className="error">{error}</p> : null}
      {!error && info ? (
        <p className="lede">
          {info.display_name}, create a Face ID or fingerprint passkey. No app install.
        </p>
      ) : null}
      {!error && !info ? <p className="lede">Loading invite…</p> : null}
      {done ? (
        <p className="notice">You are enrolled. You can close this page.</p>
      ) : null}
      {!error && !done ? (
        <button className="verify-primary" type="button" disabled={pending || !info} onClick={() => void onEnroll()}>
          {pending ? "Waiting for passkey…" : "Create passkey"}
        </button>
      ) : null}
    </main>
  );
}
