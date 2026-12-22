import Link from "next/link";

export default function HomePage() {
  return (
    <main>
      <p className="kicker">SecureAI Verify</p>
      <h1>SecureAI Verify</h1>
      <p className="lede">
        One-tap passkey approval for payment and vendor bank-detail changes. Enroll Approvers,
        send a one-time link, and keep a signed evidence receipt.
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
