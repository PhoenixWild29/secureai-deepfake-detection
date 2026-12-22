"use client";

import { SignUp, useAuth, useSignUp } from "@clerk/nextjs";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";
import {
  LEGAL_ACCEPTANCE_SESSION_KEY,
  LEGAL_EFFECTIVE_DATE,
  LEGAL_PRIVACY_PATH,
  LEGAL_TERMS_PATH,
  buildLegalAcceptanceUnsafeMetadata,
  isSignUpContinuationPath,
  parsePendingLegalAcceptance,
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

let memoryAcceptedAt: string | null = null;

function readPendingAcceptedAt(): string | null {
  try {
    return parsePendingLegalAcceptance(sessionStorage.getItem(LEGAL_ACCEPTANCE_SESSION_KEY));
  } catch {
    return memoryAcceptedAt;
  }
}

function writePendingAcceptedAt(acceptedAt: string | null): void {
  memoryAcceptedAt = acceptedAt;
  try {
    if (!acceptedAt) {
      sessionStorage.removeItem(LEGAL_ACCEPTANCE_SESSION_KEY);
      return;
    }
    sessionStorage.setItem(LEGAL_ACCEPTANCE_SESSION_KEY, JSON.stringify({ acceptedAt }));
  } catch {
    // Private mode or blocked storage: keep checkbox state only for this page view.
  }
}

function subscribePendingAcceptedAt(onStoreChange: () => void): () => void {
  window.addEventListener("storage", onStoreChange);
  window.addEventListener("secureai-legal-acceptance", onStoreChange);
  return () => {
    window.removeEventListener("storage", onStoreChange);
    window.removeEventListener("secureai-legal-acceptance", onStoreChange);
  };
}

function notifyPendingAcceptedAt(): void {
  window.dispatchEvent(new Event("secureai-legal-acceptance"));
}

export function SignUpWithTerms() {
  const pathname = usePathname() || "/sign-up";
  const router = useRouter();
  const continuation = isSignUpContinuationPath(pathname);
  const { isLoaded } = useAuth();
  const { signUp } = useSignUp();
  const acceptedAt = useSyncExternalStore(
    subscribePendingAcceptedAt,
    readPendingAcceptedAt,
    () => null,
  );
  const accepted = Boolean(acceptedAt);
  const unsafeMetadata = acceptedAt ? buildLegalAcceptanceUnsafeMetadata(acceptedAt) : undefined;
  const inProgressSignup = Boolean(signUp?.id);
  // Keep Clerk mounted on callback/verify routes so an in-progress signup can finish.
  // A continuation URL without acceptance or an in-progress signup cannot start a new one.
  const showSignUp = Boolean(unsafeMetadata || (continuation && (!isLoaded || inProgressSignup)));

  useEffect(() => {
    if (!continuation || acceptedAt || !isLoaded || inProgressSignup) {
      return;
    }
    router.replace("/sign-up");
  }, [acceptedAt, continuation, inProgressSignup, isLoaded, router]);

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
            writePendingAcceptedAt(event.target.checked ? new Date().toISOString() : null);
            notifyPendingAcceptedAt();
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

      {showSignUp ? (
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
