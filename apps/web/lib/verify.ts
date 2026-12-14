import type { TokenSource } from "./api";
import { ApiRequestError } from "./api";

export type DeliveryInfo = {
  provider: string;
  status: string;
  link: string;
  detail: string | null;
};

export type VerifyContact = {
  id: string;
  org_id: string;
  display_name: string;
  email: string | null;
  phone: string | null;
  status: string;
  enrolled_at: string | null;
  created_at: string;
  updated_at: string;
  delivery?: DeliveryInfo | null;
};

export type VerifyAction = {
  version: number;
  action_type: string;
  origin: string;
  initiator_id: string;
  request_id: string;
  parameters: Record<string, unknown>;
  display_summary: string;
};

export type VerifyRequest = {
  id: string;
  org_id: string;
  contact_id: string;
  requester_user_id: string;
  status: string;
  action: VerifyAction;
  payload_sha256: string;
  approve_token_expires_at: string;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
  delivery?: DeliveryInfo | null;
  has_evidence: boolean;
};

export type VerifyEvidence = {
  request_id: string;
  org_id: string;
  status: string;
  action: VerifyAction;
  payload: string;
  payload_sha256: string;
  signature: string;
  key_id: string;
  algorithm: string;
  decided_at: string | null;
  created_at: string;
};

export type PublicApprove = {
  request_id: string;
  status: string;
  action: VerifyAction;
  expires_at: string;
  contact_name: string;
};

export type PublicEnroll = {
  contact_id: string;
  display_name: string;
  status: string;
  expires_at: string | null;
};

async function errorText(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      return body.detail;
    }
  } catch {
    // not JSON
  }
  return `Request failed (${response.status})`;
}

async function authorized(source: TokenSource): Promise<string> {
  const token = (await source())?.trim();
  if (!token) {
    throw new Error("Sign in to continue.");
  }
  return token;
}

function orgHeaders(orgId?: string | null): Record<string, string> {
  if (!orgId) {
    return {};
  }
  return { "X-Org-Id": orgId };
}

export async function listVerifyContacts(options: {
  apiUrl: string;
  getToken: TokenSource;
  orgId: string;
}): Promise<VerifyContact[]> {
  const base = options.apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/contacts`, {
    headers: {
      Authorization: `Bearer ${await authorized(options.getToken)}`,
      ...orgHeaders(options.orgId),
    },
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as VerifyContact[];
}

export async function createVerifyContact(options: {
  apiUrl: string;
  getToken: TokenSource;
  orgId: string;
  displayName: string;
  email?: string;
  phone?: string;
}): Promise<VerifyContact> {
  const base = options.apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/contacts`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${await authorized(options.getToken)}`,
      "Content-Type": "application/json",
      ...orgHeaders(options.orgId),
    },
    body: JSON.stringify({
      display_name: options.displayName,
      email: options.email || null,
      phone: options.phone || null,
    }),
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as VerifyContact;
}

export async function listVerifyRequests(options: {
  apiUrl: string;
  getToken: TokenSource;
  orgId: string;
}): Promise<VerifyRequest[]> {
  const base = options.apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/requests`, {
    headers: {
      Authorization: `Bearer ${await authorized(options.getToken)}`,
      ...orgHeaders(options.orgId),
    },
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as VerifyRequest[];
}

export async function createVerifyRequest(options: {
  apiUrl: string;
  getToken: TokenSource;
  orgId: string;
  contactId: string;
  actionType: "payment" | "bank_change";
  origin?: "human" | "agent";
  amount?: string;
  currency?: string;
  payee?: string;
  vendor?: string;
  accountNumber: string;
  previousAccountLast4?: string;
  displaySummary?: string;
}): Promise<VerifyRequest> {
  const base = options.apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/requests`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${await authorized(options.getToken)}`,
      "Content-Type": "application/json",
      ...orgHeaders(options.orgId),
    },
    body: JSON.stringify({
      contact_id: options.contactId,
      action_type: options.actionType,
      origin: options.origin ?? "human",
      amount: options.amount ?? null,
      currency: options.currency ?? null,
      payee: options.payee ?? null,
      vendor: options.vendor ?? null,
      account_number: options.accountNumber,
      previous_account_last4: options.previousAccountLast4 ?? null,
      display_summary: options.displaySummary ?? null,
    }),
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as VerifyRequest;
}

export async function fetchVerifyEvidence(options: {
  apiUrl: string;
  getToken: TokenSource;
  orgId: string;
  requestId: string;
}): Promise<VerifyEvidence> {
  const base = options.apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/requests/${options.requestId}/evidence`, {
    headers: {
      Authorization: `Bearer ${await authorized(options.getToken)}`,
      ...orgHeaders(options.orgId),
    },
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as VerifyEvidence;
}

export async function fetchVerifyEvidencePdf(options: {
  apiUrl: string;
  getToken: TokenSource;
  orgId: string;
  requestId: string;
}): Promise<Blob> {
  const base = options.apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/requests/${options.requestId}/evidence.pdf`, {
    headers: {
      Authorization: `Bearer ${await authorized(options.getToken)}`,
      ...orgHeaders(options.orgId),
    },
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return fetched.blob();
}

export async function fetchPublicEnroll(apiUrl: string, token: string): Promise<PublicEnroll> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/enroll/${token}`);
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicEnroll;
}

export async function fetchEnrollOptions(apiUrl: string, token: string): Promise<PublicKeyCredentialCreationOptionsJSON> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/enroll/${token}/options`, { method: "POST" });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicKeyCredentialCreationOptionsJSON;
}

export async function completeEnroll(
  apiUrl: string,
  token: string,
  credential: RegistrationResponseJSON,
): Promise<PublicEnroll> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/enroll/${token}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ credential }),
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicEnroll;
}

export async function fetchPublicApprove(apiUrl: string, token: string): Promise<PublicApprove> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/approve/${token}`);
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicApprove;
}

export async function fetchApproveOptions(apiUrl: string, token: string): Promise<PublicKeyCredentialRequestOptionsJSON> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/approve/${token}/options`, { method: "POST" });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicKeyCredentialRequestOptionsJSON;
}

export type PublicDecision = {
  request_id: string;
  status: string;
  action: VerifyAction;
  decided_at: string | null;
};

export async function completeApprove(
  apiUrl: string,
  token: string,
  credential: AuthenticationResponseJSON,
): Promise<PublicDecision> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/approve/${token}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ credential }),
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicDecision;
}

export async function denyApprove(
  apiUrl: string,
  token: string,
  note?: string,
): Promise<PublicDecision> {
  const base = apiUrl.replace(/\/$/, "");
  const fetched = await fetch(`${base}/v1/verify/approve/${token}/deny`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note: note ?? null }),
  });
  if (!fetched.ok) {
    throw new ApiRequestError(fetched.status, await errorText(fetched));
  }
  return (await fetched.json()) as PublicDecision;
}

type PublicKeyCredentialCreationOptionsJSON = Record<string, unknown>;
type PublicKeyCredentialRequestOptionsJSON = Record<string, unknown>;
type RegistrationResponseJSON = Record<string, unknown>;
type AuthenticationResponseJSON = Record<string, unknown>;
