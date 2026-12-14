"use client";

import { useAuth } from "@clerk/nextjs";
import { useCallback } from "react";
import { VerifyPanel } from "./verify-panel";

export function ClerkVerify({ apiUrl }: { apiUrl: string }) {
  const { getToken } = useAuth();
  const readToken = useCallback(() => getToken(), [getToken]);
  return <VerifyPanel apiUrl={apiUrl} getToken={readToken} />;
}
