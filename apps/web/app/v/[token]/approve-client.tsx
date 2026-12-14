"use client";

import { startAuthentication } from "@simplewebauthn/browser";
import { useEffect, useState } from "react";
import {
  completeApprove,
  denyApprove,
  fetchApproveOptions,
  fetchPublicApprove,
  type PublicApprove,
} from "../../../lib/verify";

export function ApproveClient({ apiUrl, token }: { apiUrl: string; token: string }) {
  const [info, setInfo] = useState<PublicApprove | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const next = await fetchPublicApprove(apiUrl, token);
        if (!cancelled) {
          setInfo(next);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "Invalid approval link.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [apiUrl, token]);

  async function onApprove() {
    setPending(true);
    setError(null);
    try {
      const options = await fetchApproveOptions(apiUrl, token);
      const assertion = await startAuthentication({ optionsJSON: options as never });
      const result = await completeApprove(apiUrl, token, assertion as never);
      setStatus(result.status);
      setInfo((current) => (current ? { ...current, status: result.status } : current));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Approval failed.");
    } finally {
      setPending(false);
    }
  }

  async function onDeny(reportFraud: boolean) {
    setPending(true);
    setError(null);
    try {
      const result = await denyApprove(apiUrl, token, reportFraud ? "Reported as fraud" : "Denied");
      setStatus(result.status);
      setInfo((current) => (current ? { ...current, status: result.status } : current));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not deny the request.");
    } finally {
      setPending(false);
    }
  }

  const parameters = info?.action.parameters ?? {};
  const finished = status === "approved" || status === "denied" || info?.status === "approved" || info?.status === "denied";

  return (
    <main className="verify-public">
      <p className="kicker">SecureAI Verify</p>
      <h1>Approve request</h1>
      {error ? <p className="error">{error}</p> : null}
      {!error && !info ? <p className="lede">Loading request…</p> : null}
      {info ? (
        <>
          <p className="lede">Hi {info.contact_name}. Confirm exactly what you are approving.</p>
          <div className="verify-summary">
            <p className="verify-summary-text">{info.action.display_summary}</p>
            <dl className="verify-facts">
              <div>
                <dt>Type</dt>
                <dd>{info.action.action_type}</dd>
              </div>
              <div>
                <dt>Origin</dt>
                <dd>{info.action.origin}</dd>
              </div>
              {Object.entries(parameters).map(([key, value]) => (
                <div key={key}>
                  <dt>{key.replaceAll("_", " ")}</dt>
                  <dd>{String(value)}</dd>
                </div>
              ))}
            </dl>
          </div>
        </>
      ) : null}
      {finished ? (
        <p className="notice">This request is {status ?? info?.status}.</p>
      ) : null}
      {!error && !finished ? (
        <div className="verify-actions">
          <button className="verify-primary" type="button" disabled={pending || !info} onClick={() => void onApprove()}>
            {pending ? "Waiting for passkey…" : "Approve with passkey"}
          </button>
          <button className="verify-secondary" type="button" disabled={pending || !info} onClick={() => void onDeny(false)}>
            Deny
          </button>
          <button className="verify-danger" type="button" disabled={pending || !info} onClick={() => void onDeny(true)}>
            Report fraud
          </button>
        </div>
      ) : null}
    </main>
  );
}
