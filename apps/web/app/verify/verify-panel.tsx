"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import type { TokenSource } from "../../lib/api";
import {
  createVerifyContact,
  createVerifyRequest,
  fetchVerifyEvidence,
  fetchVerifyEvidencePdf,
  listVerifyContacts,
  listVerifyRequests,
  type DeliveryInfo,
  type VerifyContact,
  type VerifyEvidence,
  type VerifyRequest,
} from "../../lib/verify";
import { useWorkspace } from "../workspace";

type VerifyPanelProps = {
  apiUrl: string;
  token?: string;
  getToken?: TokenSource;
};

function DeliveryBox({ delivery }: { delivery: DeliveryInfo | null | undefined }) {
  if (!delivery) {
    return null;
  }
  return (
    <div className="notice">
      <p>
        Delivery via <code>{delivery.provider}</code> ({delivery.status}).
        {delivery.detail ? ` ${delivery.detail}` : ""}
      </p>
      {delivery.link ? (
        <>
          <p>
            <label htmlFor="verify-link">Copyable link</label>
          </p>
          <input
            id="verify-link"
            readOnly
            value={delivery.link}
            onFocus={(event) => event.currentTarget.select()}
          />
        </>
      ) : (
        <p>No copyable link in this mode. Production delivery must send the URL out-of-band.</p>
      )}
    </div>
  );
}

export function VerifyPanel({ apiUrl, token, getToken }: VerifyPanelProps) {
  const { orgId, ready } = useWorkspace();
  const source = useCallback<TokenSource>(async () => token ?? (await getToken?.()) ?? null, [token, getToken]);
  const [contacts, setContacts] = useState<VerifyContact[]>([]);
  const [requests, setRequests] = useState<VerifyRequest[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [delivery, setDelivery] = useState<DeliveryInfo | null>(null);
  const [evidence, setEvidence] = useState<VerifyEvidence | null>(null);

  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");

  const [contactId, setContactId] = useState("");
  const [actionType, setActionType] = useState<"payment" | "bank_change">("payment");
  const [amount, setAmount] = useState("12500.00");
  const [currency, setCurrency] = useState("USD");
  const [payee, setPayee] = useState("ACME Corp");
  const [vendor, setVendor] = useState("ACME Corp");
  const [accountNumber, setAccountNumber] = useState("123456789012");
  const [previousLast4, setPreviousLast4] = useState("");

  const refresh = useCallback(async () => {
    if (!orgId) {
      return;
    }
    const [nextContacts, nextRequests] = await Promise.all([
      listVerifyContacts({ apiUrl, getToken: source, orgId }),
      listVerifyRequests({ apiUrl, getToken: source, orgId }),
    ]);
    setContacts(nextContacts);
    setRequests(nextRequests);
    if (!contactId && nextContacts[0]) {
      setContactId(nextContacts[0].id);
    }
  }, [apiUrl, source, orgId, contactId]);

  useEffect(() => {
    if (!ready || !orgId) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        await refresh();
        if (!cancelled) {
          setError(null);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "Could not load Verify.");
        }
      }
    })();
    const timer = window.setInterval(() => {
      void refresh().catch(() => undefined);
    }, 5000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [ready, orgId, refresh]);

  if (!ready) {
    return null;
  }
  if (!orgId) {
    return (
      <div className="card">
        <p>Select a workspace in the header. Verify contacts and requests belong to that workspace.</p>
      </div>
    );
  }

  async function onCreateContact(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!orgId) {
      return;
    }
    setPending(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createVerifyContact({
        apiUrl,
        getToken: source,
        orgId,
        displayName,
        email,
        phone,
      });
      setDelivery(created.delivery ?? null);
      setNotice(`Invite created for ${created.display_name}.`);
      setDisplayName("");
      setEmail("");
      setPhone("");
      await refresh();
      setContactId(created.id);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not create the contact.");
    } finally {
      setPending(false);
    }
  }

  async function onCreateRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!orgId) {
      return;
    }
    setPending(true);
    setError(null);
    setNotice(null);
    setEvidence(null);
    try {
      const created = await createVerifyRequest({
        apiUrl,
        getToken: source,
        orgId,
        contactId,
        actionType,
        amount: actionType === "payment" ? amount : undefined,
        currency: actionType === "payment" ? currency : undefined,
        payee: actionType === "payment" ? payee : undefined,
        vendor: actionType === "bank_change" ? vendor : undefined,
        accountNumber,
        previousAccountLast4: previousLast4 || undefined,
      });
      setDelivery(created.delivery ?? null);
      setNotice(`Request ${created.id} is ${created.status}.`);
      await refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not create the request.");
    } finally {
      setPending(false);
    }
  }

  async function onOpenEvidence(requestId: string) {
    if (!orgId) {
      return;
    }
    setPending(true);
    setError(null);
    try {
      const next = await fetchVerifyEvidence({ apiUrl, getToken: source, orgId, requestId });
      setEvidence(next);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not load evidence.");
    } finally {
      setPending(false);
    }
  }

  async function onDownloadPdf(requestId: string) {
    if (!orgId) {
      return;
    }
    setPending(true);
    setError(null);
    try {
      const blob = await fetchVerifyEvidencePdf({ apiUrl, getToken: source, orgId, requestId });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `verify-${requestId}.pdf`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not download the PDF.");
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      {error ? <p className="error">{error}</p> : null}
      {notice ? <p className="notice">{notice}</p> : null}
      <DeliveryBox delivery={delivery} />

      <section className="card">
        <h2>Contacts</h2>
        <p className="lede">Enroll a vendor contact or executive. They register a passkey from the invite link.</p>
        <form className="stack" onSubmit={onCreateContact}>
          <label>
            Display name
            <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} required />
          </label>
          <label>
            Email (optional)
            <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
          </label>
          <label>
            Phone (optional)
            <input value={phone} onChange={(event) => setPhone(event.target.value)} />
          </label>
          <button type="submit" disabled={pending}>
            Create enroll invite
          </button>
        </form>
        <ul className="list">
          {contacts.map((contact) => (
            <li key={contact.id}>
              <strong>{contact.display_name}</strong> · {contact.status}
              {contact.email ? ` · ${contact.email}` : ""}
            </li>
          ))}
        </ul>
      </section>

      <section className="card">
        <h2>New verification</h2>
        <p className="lede">Bind a payment or bank-change action to an enrolled contact. Origin is recorded for later agent gating.</p>
        <form className="stack" onSubmit={onCreateRequest}>
          <label>
            Contact
            <select value={contactId} onChange={(event) => setContactId(event.target.value)} required>
              <option value="">Select…</option>
              {contacts
                .filter((contact) => contact.status === "enrolled")
                .map((contact) => (
                  <option key={contact.id} value={contact.id}>
                    {contact.display_name}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Action type
            <select
              value={actionType}
              onChange={(event) => setActionType(event.target.value as "payment" | "bank_change")}
            >
              <option value="payment">Payment</option>
              <option value="bank_change">Bank change</option>
            </select>
          </label>
          {actionType === "payment" ? (
            <>
              <label>
                Amount
                <input value={amount} onChange={(event) => setAmount(event.target.value)} required />
              </label>
              <label>
                Currency
                <input value={currency} onChange={(event) => setCurrency(event.target.value.toUpperCase())} required />
              </label>
              <label>
                Payee
                <input value={payee} onChange={(event) => setPayee(event.target.value)} required />
              </label>
            </>
          ) : (
            <>
              <label>
                Vendor
                <input value={vendor} onChange={(event) => setVendor(event.target.value)} required />
              </label>
              <label>
                Previous account last 4 (optional)
                <input value={previousLast4} onChange={(event) => setPreviousLast4(event.target.value)} />
              </label>
            </>
          )}
          <label>
            Account number
            <input value={accountNumber} onChange={(event) => setAccountNumber(event.target.value)} required />
          </label>
          <button type="submit" disabled={pending || !contactId}>
            Send verification
          </button>
        </form>
      </section>

      <section className="card">
        <h2>Requests</h2>
        <ul className="list">
          {requests.map((row) => (
            <li key={row.id}>
              <div>
                <strong>{row.action.display_summary}</strong>
                <div className="muted">
                  {row.id} · {row.status} · {row.action.origin} · {row.action.action_type}
                </div>
              </div>
              {row.has_evidence ? (
                <div className="row-actions">
                  <button type="button" disabled={pending} onClick={() => void onOpenEvidence(row.id)}>
                    Evidence
                  </button>
                  <button type="button" disabled={pending} onClick={() => void onDownloadPdf(row.id)}>
                    PDF
                  </button>
                </div>
              ) : null}
            </li>
          ))}
        </ul>
        {evidence ? (
          <div className="notice">
            <p>
              Evidence for <code>{evidence.request_id}</code> signed with {evidence.algorithm} key{" "}
              <code>{evidence.key_id}</code>.
            </p>
            <pre className="code-block">{evidence.payload}</pre>
          </div>
        ) : null}
      </section>
    </>
  );
}
