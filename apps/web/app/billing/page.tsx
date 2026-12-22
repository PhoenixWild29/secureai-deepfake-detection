import type { Metadata } from "next";
import Link from "next/link";
import { auth } from "@clerk/nextjs/server";
import { AuthGate } from "../auth-gate";
import { apiUrl, clerkEnabled } from "../../lib/clerk-config";
import { BillingPanel } from "./billing-panel";
import { ClerkBilling } from "./clerk-billing";

export const metadata: Metadata = {
  title: "Billing",
  description: "Manage your SecureAI Verify plan, seats, and Stripe billing portal.",
};

export default async function BillingPage({
  searchParams,
}: {
  searchParams: Promise<{ checkout?: string }>;
}) {
  const base = apiUrl();
  const query = await searchParams;
  const notice =
    query.checkout === "success"
      ? "Payment received. The plan updates when Stripe notifies the API."
      : query.checkout === "cancel"
        ? "Checkout was canceled. The current plan is unchanged."
        : null;
  if (clerkEnabled()) {
    await auth.protect();
    return (
      <main>
        <p className="kicker">SecureAI Verify</p>
        <h1>Billing</h1>
        <p className="lede">
          Plan, usage, and workspaces for the signed-in SecureAI Verify account.
        </p>
        <ClerkBilling apiUrl={base} notice={notice} />
        <p className="note">
          <Link href="/terms">Terms of Service</Link>
          {" · "}
          <Link href="/privacy">Privacy Policy</Link>
        </p>
      </main>
    );
  }
  if (process.env.NEXT_PUBLIC_AUTH_MODE === "dev") {
    return (
      <main>
        <p className="kicker">Local only</p>
        <h1>Billing</h1>
        <p className="lede">
          This workstation uses the dev credential. Stripe stays in test mode, and an empty
          Stripe key disables Checkout.
        </p>
        <BillingPanel apiUrl={base} token="dev" notice={notice} />
        <p className="note">
          <Link href="/terms">Terms of Service</Link>
          {" · "}
          <Link href="/privacy">Privacy Policy</Link>
        </p>
      </main>
    );
  }
  return <AuthGate title="Billing" />;
}
