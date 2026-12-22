"use client";

import { SignInButton, UserButton, useAuth } from "@clerk/nextjs";

export function AuthButtons() {
  const { isSignedIn } = useAuth();
  if (isSignedIn) {
    return <UserButton />;
  }
  // Redirect to /sign-in so OAuth transfers cannot create an account without terms.
  return <SignInButton mode="redirect" />;
}
