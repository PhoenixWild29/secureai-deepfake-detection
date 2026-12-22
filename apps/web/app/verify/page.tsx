import type { Metadata } from "next";
import { auth } from "@clerk/nextjs/server";
import { AuthGate } from "../auth-gate";
import { apiUrl, clerkEnabled } from "../../lib/clerk-config";
import { ClerkVerify } from "./clerk-verify";
import { VerifyPanel } from "./verify-panel";

export const metadata: Metadata = {
  title: "Approvals",
  description:
    "Enroll Approvers, request passkey confirmation, and download signed SecureAI Verify evidence.",
};

export default async function VerifyPage() {
  const base = apiUrl();
  if (clerkEnabled()) {
    await auth.protect();
    return (
      <main>
        <p className="kicker">SecureAI Verify</p>
        <h1>Approvals</h1>
        <p className="lede">
          Stop payment and vendor bank-change fraud with one-tap passkey approval. Enroll contacts,
          request verification, and download signed evidence.
        </p>
        <ClerkVerify apiUrl={base} />
      </main>
    );
  }
  if (process.env.NEXT_PUBLIC_AUTH_MODE === "dev") {
    return (
      <main>
        <p className="kicker">Local only</p>
        <h1>Approvals</h1>
        <p className="lede">
          This workstation uses the dev credential. Delivery uses the console provider and returns a
          copyable link.
        </p>
        <VerifyPanel apiUrl={base} token="dev" />
      </main>
    );
  }
  return <AuthGate title="Verify" />;
}
