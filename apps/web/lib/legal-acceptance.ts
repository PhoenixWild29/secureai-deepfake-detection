/** Terms / Privacy acceptance recorded on Clerk user.unsafeMetadata at signup. */

export const LEGAL_EFFECTIVE_DATE = "2026-12-22";
export const LEGAL_TERMS_PATH = "/terms";
export const LEGAL_PRIVACY_PATH = "/privacy";
export const LEGAL_ACCEPTANCE_METADATA_KEY = "legalAcceptance";
export const LEGAL_ACCEPTANCE_SESSION_KEY = "secureai.verify.legalAcceptance";

export type LegalAcceptanceRecord = {
  acceptedAt: string;
  termsEffectiveDate: string;
  privacyEffectiveDate: string;
  termsPath: string;
  privacyPath: string;
  userId?: string;
};

export type LegalAcceptanceUnsafeMetadata = {
  [LEGAL_ACCEPTANCE_METADATA_KEY]: LegalAcceptanceRecord;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function buildLegalAcceptanceRecord(
  acceptedAt: string,
  userId?: string,
): LegalAcceptanceRecord {
  const record: LegalAcceptanceRecord = {
    acceptedAt,
    termsEffectiveDate: LEGAL_EFFECTIVE_DATE,
    privacyEffectiveDate: LEGAL_EFFECTIVE_DATE,
    termsPath: LEGAL_TERMS_PATH,
    privacyPath: LEGAL_PRIVACY_PATH,
  };
  if (userId) {
    record.userId = userId;
  }
  return record;
}

export function buildLegalAcceptanceUnsafeMetadata(
  acceptedAt: string,
  userId?: string,
): LegalAcceptanceUnsafeMetadata {
  return {
    [LEGAL_ACCEPTANCE_METADATA_KEY]: buildLegalAcceptanceRecord(acceptedAt, userId),
  };
}

export function readLegalAcceptance(
  unsafeMetadata: unknown,
): LegalAcceptanceRecord | null {
  if (!isRecord(unsafeMetadata)) {
    return null;
  }
  const raw = unsafeMetadata[LEGAL_ACCEPTANCE_METADATA_KEY];
  if (!isRecord(raw)) {
    return null;
  }
  if (
    typeof raw.acceptedAt !== "string" ||
    typeof raw.termsEffectiveDate !== "string" ||
    typeof raw.privacyEffectiveDate !== "string" ||
    typeof raw.termsPath !== "string" ||
    typeof raw.privacyPath !== "string"
  ) {
    return null;
  }
  const record: LegalAcceptanceRecord = {
    acceptedAt: raw.acceptedAt,
    termsEffectiveDate: raw.termsEffectiveDate,
    privacyEffectiveDate: raw.privacyEffectiveDate,
    termsPath: raw.termsPath,
    privacyPath: raw.privacyPath,
  };
  if (typeof raw.userId === "string" && raw.userId.length > 0) {
    record.userId = raw.userId;
  }
  return record;
}

/** True when signup stored acceptance but the Clerk user id has not been stamped yet. */
export function needsLegalAcceptanceUserIdStamp(
  unsafeMetadata: unknown,
  userId: string,
): boolean {
  const record = readLegalAcceptance(unsafeMetadata);
  if (!record || !userId) {
    return false;
  }
  return record.userId !== userId;
}

export function parsePendingLegalAcceptance(raw: string | null): string | null {
  if (!raw) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || typeof parsed.acceptedAt !== "string" || !parsed.acceptedAt) {
      return null;
    }
    return parsed.acceptedAt;
  } catch {
    return null;
  }
}

export function isSignUpContinuationPath(pathname: string): boolean {
  const path = pathname.split("?")[0]?.replace(/\/+$/, "") ?? "";
  if (!path.startsWith("/sign-up/")) {
    return false;
  }
  const rest = path.slice("/sign-up/".length);
  const first = rest.split("/")[0] ?? "";
  return (
    first === "sso-callback" ||
    first === "continue" ||
    first.startsWith("verify-") ||
    first.startsWith("factor-")
  );
}

export function mergeLegalAcceptanceUserId(
  unsafeMetadata: Record<string, unknown> | null | undefined,
  userId: string,
): Record<string, unknown> | null {
  const current = unsafeMetadata ?? {};
  const record = readLegalAcceptance(current);
  if (!record || record.userId === userId) {
    return null;
  }
  return {
    ...current,
    [LEGAL_ACCEPTANCE_METADATA_KEY]: {
      ...record,
      userId,
    },
  };
}
