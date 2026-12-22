"use client";

import { UserButton, useAuth, useClerk } from "@clerk/nextjs";

export function AuthButtons() {
  const { isSignedIn } = useAuth();
  const clerk = useClerk();
  if (isSignedIn) {
    return <UserButton />;
  }
  // SignInButton does not forward `transferable`. Open the same modal with
  // OAuth transfer disabled so a new Google user cannot skip /sign-up.
  return (
    <button
      type="button"
      onClick={() =>
        clerk.openSignIn({
          withSignUp: false,
          transferable: false,
          signUpUrl: "/sign-up",
        })
      }
    >
      Sign in
    </button>
  );
}
