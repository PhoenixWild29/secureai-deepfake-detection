import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Sign in",
  description: "Sign in to SecureAI Verify to manage Approvers, approval requests, and billing.",
};

export default async function SignInPage() {
  if (!process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY) {
    return (
      <main>
        <p className="kicker">SecureAI Verify</p>
        <h1>Sign in</h1>
        <p className="lede">
          Add NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY and CLERK_SECRET_KEY to enable
          Clerk. A private workstation can use NEXT_PUBLIC_AUTH_MODE=dev with
          AUTH_MODE=dev on the API instead.
        </p>
      </main>
    );
  }
  const { SignIn } = await import("@clerk/nextjs");
  return (
    <main>
      <p className="kicker">SecureAI Verify</p>
      <h1>Sign in</h1>
      {/* Existing accounts can sign in. New accounts must accept terms on /sign-up. */}
      <SignIn withSignUp={false} transferable={false} signUpUrl="/sign-up" />
      <p className="note">
        Need an account? <Link href="/sign-up">Sign up</Link>
      </p>
    </main>
  );
}
