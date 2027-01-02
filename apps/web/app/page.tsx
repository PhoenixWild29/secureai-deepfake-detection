import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  openGraph: {
    title: "SecureAI Verify — One tap, not one phone call",
  },
  twitter: {
    title: "SecureAI Verify — One tap, not one phone call",
  },
};

export default function HomePage() {
  return (
    <main>
      <p className="kicker">SecureAI Verify</p>
      <h1>SecureAI Verify</h1>
      <p className="lede">
        One-tap passkey approval for payment and vendor bank-detail changes. Enroll Approvers,
        send a one-time link. On paid plans, you keep a signed record of what was approved.
      </p>
      <div className="card">
        <p>
          Sign in to manage Approvers and approval requests. Public enroll and approve links do not
          require a workspace account.
        </p>
        <p>
          <Link href="/verify">Approvals</Link>
          {" · "}
          <Link href="/billing">Billing</Link>
          {" · "}
          <Link href="/sign-in">Sign in</Link>
        </p>
      </div>
    </main>
  );
}
