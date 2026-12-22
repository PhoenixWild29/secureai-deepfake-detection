import type { Metadata } from "next";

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
      {/* Keep sign-in working; send new accounts to /sign-up so terms acceptance is required. */}
      <SignIn withSignUp={false} signUpUrl="/sign-up" />
    </main>
  );
}
