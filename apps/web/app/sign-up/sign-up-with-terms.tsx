"use client";

import { SignUp } from "@clerk/nextjs";
import Link from "next/link";
import { useState } from "react";
import {
  LEGAL_EFFECTIVE_DATE,
  LEGAL_PRIVACY_PATH,
  LEGAL_TERMS_PATH,
  buildLegalAcceptanceUnsafeMetadata,
} from "../../lib/legal-acceptance";

function formatEffectiveDate(isoDate: string): string {
  const [year, month, day] = isoDate.split("-").map(Number);
  if (!year || !month || !day) {
    return isoDate;
  }
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString("en-US", {
    month: "long",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function SignUpWithTerms() {
  const [accepted, setAccepted] = useState(false);
  const [acceptedAt, setAcceptedAt] = useState<string | null>(null);
  const unsafeMetadata =
    accepted && acceptedAt ? buildLegalAcceptanceUnsafeMetadata(acceptedAt) : undefined;

  return (
    <div className="sign-up-terms">
      <label className="legal-acceptance" htmlFor="legal-acceptance">
        <input
          id="legal-acceptance"
          name="legalAcceptance"
          type="checkbox"
          checked={accepted}
          required
          aria-required="true"
          onChange={(event) => {
            const next = event.target.checked;
            setAccepted(next);
            setAcceptedAt(next ? new Date().toISOString() : null);
          }}
        />
        <span>
          I agree to the{" "}
          <Link href={LEGAL_TERMS_PATH} target="_blank" rel="noopener noreferrer">
            Terms of Service
          </Link>{" "}
          and{" "}
          <Link href={LEGAL_PRIVACY_PATH} target="_blank" rel="noopener noreferrer">
            Privacy Policy
          </Link>{" "}
          (effective {formatEffectiveDate(LEGAL_EFFECTIVE_DATE)}).
        </span>
      </label>

      {accepted && unsafeMetadata ? (
        <SignUp unsafeMetadata={unsafeMetadata} signInUrl="/sign-in" />
      ) : (
        <p className="note legal-acceptance-gate">
          Accept the Terms of Service and Privacy Policy to create an account. Existing accounts
          can <Link href="/sign-in">sign in</Link> without this step.
        </p>
      )}
    </div>
  );
}
