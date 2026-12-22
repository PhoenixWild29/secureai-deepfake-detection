"use client";

import { SignInButton, UserButton, useAuth } from "@clerk/nextjs";

export function AuthButtons() {
  const { isSignedIn } = useAuth();
  if (isSignedIn) {
    return <UserButton />;
  }
  // Modal sign-in only — signup must go through /sign-up for terms acceptance.
  return <SignInButton mode="modal" withSignUp={false} />;
}
